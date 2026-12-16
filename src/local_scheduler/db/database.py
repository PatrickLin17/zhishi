from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from local_scheduler.paths import default_db_path, ensure_parent
from local_scheduler.rules import DEFAULT_RULES


SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Database:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else default_db_path()
        ensure_parent(self.path)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        init_database(self.path)


def init_database(path: Path | str | None = None) -> Path:
    db_path = Path(path) if path else default_db_path()
    ensure_parent(db_path)
    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(schema)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _migrate(conn: sqlite3.Connection) -> None:
    _migrate_flat_master_data(conn)

    productivity_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(productivity)").fetchall()
    }
    if "cpd_mode" not in productivity_columns:
        conn.execute("ALTER TABLE productivity ADD COLUMN cpd_mode TEXT NOT NULL DEFAULT 'fixed'")
    if "cpd_percent" not in productivity_columns:
        conn.execute("ALTER TABLE productivity ADD COLUMN cpd_percent REAL")

    columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(schedule_request)").fetchall()
    }
    if "target_employee_id" not in columns:
        conn.execute("ALTER TABLE schedule_request ADD COLUMN target_employee_id INTEGER")
    if "leave_type" not in columns:
        conn.execute("ALTER TABLE schedule_request ADD COLUMN leave_type TEXT NOT NULL DEFAULT ''")
    decision_status_added = "decision_status" not in columns
    if decision_status_added:
        conn.execute("ALTER TABLE schedule_request ADD COLUMN decision_status TEXT NOT NULL DEFAULT 'applied'")
    if "bound_version_id" not in columns:
        conn.execute("ALTER TABLE schedule_request ADD COLUMN bound_version_id INTEGER")
    if "revision" not in columns:
        conn.execute("ALTER TABLE schedule_request ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
    if "updated_at" not in columns:
        conn.execute("ALTER TABLE schedule_request ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
        conn.execute("UPDATE schedule_request SET updated_at = COALESCE(NULLIF(created_at, ''), CURRENT_TIMESTAMP)")

    if decision_status_added:
        conn.execute(
            """
            UPDATE schedule_request
            SET decision_status = CASE
                WHEN request_type IN ('rest_prefer', 'must_work', 'prefer', 'avoid') THEN 'adopted'
                ELSE 'applied'
            END
            """
        )
    conn.execute(
        """
        UPDATE schedule_request
        SET bound_version_id = (
            SELECT version_id
            FROM schedule_version version
            WHERE version.cycle_id = schedule_request.cycle_id AND version.is_current = 1
            LIMIT 1
        )
        WHERE bound_version_id IS NULL
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_request_event (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id INTEGER NOT NULL,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            bound_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
            action TEXT NOT NULL,
            before_json TEXT NOT NULL DEFAULT '{}',
            after_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_schedule_request_event_request
        ON schedule_request_event(cycle_id, request_id, event_id DESC)
        """
    )
    migrated_rows = conn.execute(
        """
        SELECT request.*
        FROM schedule_request request
        WHERE NOT EXISTS (
            SELECT 1 FROM schedule_request_event event
            WHERE event.cycle_id = request.cycle_id AND event.request_id = request.id
        )
        """
    ).fetchall()
    for row in migrated_rows:
        snapshot = {key: row[key] for key in row.keys()}
        conn.execute(
            """
            INSERT INTO schedule_request_event(
                request_id, cycle_id, bound_version_id, action, before_json, after_json, created_at
            )
            VALUES(?, ?, ?, 'migrated', '{}', ?, COALESCE(NULLIF(?, ''), CURRENT_TIMESTAMP))
            """,
            (
                int(row["id"]),
                int(row["cycle_id"]),
                row["bound_version_id"],
                json.dumps(snapshot, ensure_ascii=False, default=str),
                row["updated_at"],
            ),
        )

    demand_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(demand_forecast)").fetchall()
    }
    if "forecast_hour" not in demand_columns:
        conn.execute("ALTER TABLE demand_forecast ADD COLUMN forecast_hour TEXT")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS forecast_interval (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            forecast_date TEXT NOT NULL,
            start_minute INTEGER NOT NULL,
            end_minute INTEGER NOT NULL,
            position_name TEXT NOT NULL DEFAULT '',
            forecast_volume REAL NOT NULL,
            correction_percent REAL NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'forecast_interval',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(start_minute >= 0 AND start_minute < 1440),
            CHECK(end_minute > start_minute AND end_minute <= 1440)
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_forecast_interval_cycle_date
        ON forecast_interval(cycle_id, forecast_date, position_name, start_minute)
        """
    )

    shift_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(shift)").fetchall()
    }
    if "paid_hours" not in shift_columns:
        conn.execute("ALTER TABLE shift ADD COLUMN paid_hours REAL NOT NULL DEFAULT 8")
        shift_columns.add("paid_hours")
    if "color_hex" not in shift_columns:
        conn.execute("ALTER TABLE shift ADD COLUMN color_hex TEXT NOT NULL DEFAULT ''")
        shift_columns.add("color_hex")

    position_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(position)").fetchall()
    }
    if "default_minimum_staff" not in position_columns:
        conn.execute("ALTER TABLE position ADD COLUMN default_minimum_staff INTEGER NOT NULL DEFAULT 0")
        position_columns.add("default_minimum_staff")
    if "use_forecast_capacity" not in position_columns:
        conn.execute("ALTER TABLE position ADD COLUMN use_forecast_capacity INTEGER NOT NULL DEFAULT 1")
        position_columns.add("use_forecast_capacity")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS position_shift_staffing (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            position_name TEXT NOT NULL,
            shift_id INTEGER NOT NULL REFERENCES shift(id) ON DELETE CASCADE,
            minimum_staff INTEGER NOT NULL DEFAULT 0,
            maximum_staff INTEGER,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(position_name, shift_id),
            CHECK(maximum_staff IS NULL OR maximum_staff >= minimum_staff)
        )
        """
    )
    if "default_minimum_staff" in position_columns:
        conn.execute(
            """
            INSERT OR IGNORE INTO position_shift_staffing(position_name, shift_id, minimum_staff, maximum_staff, is_active)
            SELECT p.position_name, s.id, p.default_minimum_staff, NULL, 1
            FROM position p
            JOIN shift s
              ON s.is_work_shift = 1
             AND p.default_minimum_staff > 0
             AND p.is_active = 1
             AND (
                  s.position_name = p.position_name
                  OR s.position_name LIKE '%' || p.position_name || '%'
             )
            """
        )

    demand_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(demand_forecast)").fetchall()
    }
    if "maximum_staff" not in demand_columns:
        conn.execute("ALTER TABLE demand_forecast ADD COLUMN maximum_staff INTEGER")
        demand_columns.add("maximum_staff")
    if "buffer_staff" not in demand_columns:
        conn.execute("ALTER TABLE demand_forecast ADD COLUMN buffer_staff INTEGER NOT NULL DEFAULT 0")
        demand_columns.add("buffer_staff")
    if "is_retired" not in demand_columns:
        conn.execute("ALTER TABLE demand_forecast ADD COLUMN is_retired INTEGER NOT NULL DEFAULT 0")
        demand_columns.add("is_retired")
    if "retired_at" not in demand_columns:
        conn.execute("ALTER TABLE demand_forecast ADD COLUMN retired_at TEXT")
        demand_columns.add("retired_at")
    if "retirement_reason" not in demand_columns:
        conn.execute("ALTER TABLE demand_forecast ADD COLUMN retirement_reason TEXT NOT NULL DEFAULT ''")

    conflict_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(schedule_conflict)").fetchall()
    }
    conflict_additions = {
        "resolution_status": "TEXT NOT NULL DEFAULT 'open'",
        "resolution_note": "TEXT NOT NULL DEFAULT ''",
        "resolved_by": "TEXT NOT NULL DEFAULT ''",
        "resolved_at": "TEXT",
    }
    for column, ddl in conflict_additions.items():
        if column not in conflict_columns:
            conn.execute(f"ALTER TABLE schedule_conflict ADD COLUMN {column} {ddl}")

    change_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(schedule_change_log)").fetchall()
    }
    if "old_content" not in change_columns:
        conn.execute("ALTER TABLE schedule_change_log ADD COLUMN old_content TEXT NOT NULL DEFAULT ''")
    if "new_content" not in change_columns:
        conn.execute("ALTER TABLE schedule_change_log ADD COLUMN new_content TEXT NOT NULL DEFAULT ''")
    if "version_id" not in change_columns:
        conn.execute("ALTER TABLE schedule_change_log ADD COLUMN version_id INTEGER")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_version (
            version_id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            version_name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_by_action TEXT NOT NULL,
            base_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
            rule_template_json TEXT NOT NULL DEFAULT '{}',
            rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
            score_snapshot_json TEXT NOT NULL DEFAULT '{}',
            conflict_snapshot_json TEXT NOT NULL DEFAULT '[]',
            fairness_snapshot_json TEXT NOT NULL DEFAULT '[]',
            policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
            forecast_snapshot_json TEXT NOT NULL DEFAULT '[]',
            position_scope_json TEXT NOT NULL DEFAULT '[]',
            backup_mode TEXT NOT NULL DEFAULT 'disabled',
            upstream_cycle_id INTEGER,
            upstream_publication_id INTEGER,
            upstream_version_id INTEGER,
            upstream_status TEXT NOT NULL DEFAULT '',
            upstream_basis_fingerprint TEXT NOT NULL DEFAULT '',
            upstream_fingerprint TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            is_current INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    version_columns = _table_columns(conn, "schedule_version")
    if "rule_snapshot_json" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN rule_snapshot_json TEXT NOT NULL DEFAULT '{}'")
        version_columns.add("rule_snapshot_json")
    if "fairness_snapshot_json" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN fairness_snapshot_json TEXT NOT NULL DEFAULT '[]'")
        version_columns.add("fairness_snapshot_json")
    if "policy_snapshot_json" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN policy_snapshot_json TEXT NOT NULL DEFAULT '{}'")
        version_columns.add("policy_snapshot_json")
    if "forecast_snapshot_json" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN forecast_snapshot_json TEXT NOT NULL DEFAULT '[]'")
        version_columns.add("forecast_snapshot_json")
    if "position_scope_json" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN position_scope_json TEXT NOT NULL DEFAULT '[]'")
        version_columns.add("position_scope_json")
    if "backup_mode" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN backup_mode TEXT NOT NULL DEFAULT 'disabled'")
    if "upstream_cycle_id" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN upstream_cycle_id INTEGER")
    if "upstream_publication_id" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN upstream_publication_id INTEGER")
    if "upstream_version_id" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN upstream_version_id INTEGER")
    if "upstream_status" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN upstream_status TEXT NOT NULL DEFAULT ''")
    if "upstream_basis_fingerprint" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN upstream_basis_fingerprint TEXT NOT NULL DEFAULT ''")
    if "upstream_fingerprint" not in version_columns:
        conn.execute("ALTER TABLE schedule_version ADD COLUMN upstream_fingerprint TEXT NOT NULL DEFAULT ''")

    forecast_columns = _table_columns(conn, "forecast_interval")
    if "correction_percent" not in forecast_columns:
        conn.execute("ALTER TABLE forecast_interval ADD COLUMN correction_percent REAL NOT NULL DEFAULT 0")

    duty_roster_columns = _table_columns(conn, "duty_roster_plan")
    if "display_options_json" not in duty_roster_columns:
        conn.execute("ALTER TABLE duty_roster_plan ADD COLUMN display_options_json TEXT NOT NULL DEFAULT '{}'")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS local_holiday (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            holiday_date TEXT NOT NULL UNIQUE,
            holiday_name TEXT NOT NULL DEFAULT '',
            multiplier REAL NOT NULL DEFAULT 1 CHECK(multiplier > 0),
            day_type TEXT NOT NULL DEFAULT 'holiday' CHECK(day_type IN ('holiday', 'makeup_workday')),
            staffing_mode TEXT NOT NULL DEFAULT 'normal' CHECK(staffing_mode IN ('minimum', 'normal', 'buffer')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    holiday_columns = _table_columns(conn, "local_holiday")
    if "day_type" not in holiday_columns:
        conn.execute("ALTER TABLE local_holiday ADD COLUMN day_type TEXT NOT NULL DEFAULT 'holiday'")
    if "staffing_mode" not in holiday_columns:
        conn.execute("ALTER TABLE local_holiday ADD COLUMN staffing_mode TEXT NOT NULL DEFAULT 'normal'")
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_local_holiday_date
        ON local_holiday(holiday_date)
        """
    )

    schedule_job_columns = _table_columns(conn, "schedule_job")
    if "performance_profile" not in schedule_job_columns:
        conn.execute("ALTER TABLE schedule_job ADD COLUMN performance_profile TEXT NOT NULL DEFAULT 'balanced'")
        schedule_job_columns.add("performance_profile")
    if "job_kind" not in schedule_job_columns:
        conn.execute("ALTER TABLE schedule_job ADD COLUMN job_kind TEXT NOT NULL DEFAULT 'auto_schedule'")
        schedule_job_columns.add("job_kind")
    if "position_scope_json" not in schedule_job_columns:
        conn.execute("ALTER TABLE schedule_job ADD COLUMN position_scope_json TEXT NOT NULL DEFAULT '[]'")
        schedule_job_columns.add("position_scope_json")
    if "backup_mode" not in schedule_job_columns:
        conn.execute("ALTER TABLE schedule_job ADD COLUMN backup_mode TEXT NOT NULL DEFAULT 'disabled'")
    if "write_guard_json" not in schedule_job_columns:
        conn.execute("ALTER TABLE schedule_job ADD COLUMN write_guard_json TEXT NOT NULL DEFAULT '{}'")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schedule_candidate_batch (
            batch_id TEXT PRIMARY KEY,
            worker_job_id TEXT NOT NULL UNIQUE REFERENCES schedule_job(job_id) ON DELETE CASCADE,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            status TEXT NOT NULL,
            base_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
            performance_profile TEXT NOT NULL DEFAULT 'balanced',
            policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
            position_scope_json TEXT NOT NULL DEFAULT '[]',
            backup_mode TEXT NOT NULL DEFAULT 'disabled',
            rule_template_json TEXT NOT NULL DEFAULT '{}',
            rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
            base_schedule_json TEXT NOT NULL DEFAULT '[]',
            base_metrics_json TEXT NOT NULL DEFAULT '{}',
            base_employee_load_json TEXT NOT NULL DEFAULT '[]',
            write_guard_json TEXT NOT NULL DEFAULT '{}',
            progress_percent INTEGER NOT NULL DEFAULT 0,
            phase TEXT NOT NULL DEFAULT '排队中',
            message TEXT NOT NULL DEFAULT '',
            error_message TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at TEXT,
            finished_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_schedule_candidate_batch_cycle_created
        ON schedule_candidate_batch(cycle_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS schedule_candidate_plan (
            plan_id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL REFERENCES schedule_candidate_batch(batch_id) ON DELETE CASCADE,
            profile TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            solver_status TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            result_json TEXT NOT NULL DEFAULT '{}',
            metrics_json TEXT NOT NULL DEFAULT '{}',
            employee_deltas_json TEXT NOT NULL DEFAULT '[]',
            error_message TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at TEXT,
            finished_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(batch_id, profile),
            UNIQUE(batch_id, sequence)
        );
        CREATE INDEX IF NOT EXISTS idx_schedule_candidate_plan_batch_sequence
        ON schedule_candidate_plan(batch_id, sequence);

        CREATE TABLE IF NOT EXISTS schedule_candidate_plan_assignment (
            plan_id TEXT NOT NULL REFERENCES schedule_candidate_plan(plan_id) ON DELETE CASCADE,
            schedule_date TEXT NOT NULL,
            employee_id INTEGER NOT NULL,
            employee_code TEXT NOT NULL DEFAULT '',
            employee_name TEXT NOT NULL DEFAULT '',
            shift_id INTEGER,
            shift_code TEXT NOT NULL DEFAULT '',
            shift_name TEXT NOT NULL DEFAULT '',
            position_name TEXT NOT NULL DEFAULT '',
            is_backup INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'auto',
            is_locked INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            explanation TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(plan_id, schedule_date, employee_id)
        );
        CREATE INDEX IF NOT EXISTS idx_schedule_candidate_plan_assignment_date
        ON schedule_candidate_plan_assignment(plan_id, schedule_date);
        """
    )
    candidate_batch_columns = _table_columns(conn, "schedule_candidate_batch")
    if "position_scope_json" not in candidate_batch_columns:
        conn.execute("ALTER TABLE schedule_candidate_batch ADD COLUMN position_scope_json TEXT NOT NULL DEFAULT '[]'")
        candidate_batch_columns.add("position_scope_json")
    if "backup_mode" not in candidate_batch_columns:
        conn.execute("ALTER TABLE schedule_candidate_batch ADD COLUMN backup_mode TEXT NOT NULL DEFAULT 'disabled'")
    if "write_guard_json" not in candidate_batch_columns:
        conn.execute("ALTER TABLE schedule_candidate_batch ADD COLUMN write_guard_json TEXT NOT NULL DEFAULT '{}'")

    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_schedule_version_cycle
        ON schedule_version(cycle_id, created_at, version_id)
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_schedule_version_current
        ON schedule_version(cycle_id)
        WHERE is_current = 1
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_version_assignment (
            version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE CASCADE,
            schedule_date TEXT NOT NULL,
            employee_id INTEGER NOT NULL,
            employee_code TEXT NOT NULL DEFAULT '',
            employee_name TEXT NOT NULL DEFAULT '',
            shift_id INTEGER,
            shift_code TEXT NOT NULL DEFAULT '',
            shift_name TEXT NOT NULL DEFAULT '',
            position_name TEXT NOT NULL DEFAULT '',
            is_backup INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'auto',
            is_locked INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            explanation TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(version_id, schedule_date, employee_id)
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_schedule_version_assignment_date
        ON schedule_version_assignment(version_id, schedule_date)
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_publication (
            publication_id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE RESTRICT,
            version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
            action TEXT NOT NULL CHECK(action IN ('publish', 'republish', 'withdraw')),
            previous_publication_id INTEGER REFERENCES schedule_publication(publication_id) ON DELETE RESTRICT,
            facts_json TEXT NOT NULL DEFAULT '[]',
            facts_fingerprint TEXT NOT NULL DEFAULT '',
            operator_name TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_schedule_publication_cycle
        ON schedule_publication(cycle_id, publication_id DESC)
        """
    )
    publication_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(schedule_publication)").fetchall()
    }
    if "summary_json" not in publication_columns:
        conn.execute("ALTER TABLE schedule_publication ADD COLUMN summary_json TEXT NOT NULL DEFAULT '{}'")
    if "brief_json" not in publication_columns:
        conn.execute("ALTER TABLE schedule_publication ADD COLUMN brief_json TEXT NOT NULL DEFAULT '{}'")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_publication_delivery (
            delivery_id INTEGER PRIMARY KEY AUTOINCREMENT,
            publication_id INTEGER NOT NULL REFERENCES schedule_publication(publication_id) ON DELETE RESTRICT,
            previous_delivery_id INTEGER REFERENCES schedule_publication_delivery(delivery_id) ON DELETE RESTRICT,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE RESTRICT,
            version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
            employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE RESTRICT,
            employee_code TEXT NOT NULL DEFAULT '',
            employee_name TEXT NOT NULL DEFAULT '',
            employee_alias TEXT NOT NULL DEFAULT '',
            published_at TEXT NOT NULL,
            content_json TEXT NOT NULL DEFAULT '{}',
            content_fingerprint TEXT NOT NULL DEFAULT '',
            assignment_fingerprint TEXT NOT NULL DEFAULT '',
            requires_reconfirmation INTEGER NOT NULL DEFAULT 0 CHECK(requires_reconfirmation IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(publication_id, employee_id)
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_schedule_publication_delivery_publication
        ON schedule_publication_delivery(publication_id, employee_code, delivery_id)
        """
    )
    delivery_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(schedule_publication_delivery)").fetchall()
    }
    if "previous_delivery_id" not in delivery_columns:
        conn.execute(
            "ALTER TABLE schedule_publication_delivery "
            "ADD COLUMN previous_delivery_id INTEGER REFERENCES schedule_publication_delivery(delivery_id) ON DELETE RESTRICT"
        )
    if "assignment_fingerprint" not in delivery_columns:
        conn.execute(
            "ALTER TABLE schedule_publication_delivery ADD COLUMN assignment_fingerprint TEXT NOT NULL DEFAULT ''"
        )
    if "requires_reconfirmation" not in delivery_columns:
        conn.execute(
            "ALTER TABLE schedule_publication_delivery ADD COLUMN requires_reconfirmation INTEGER NOT NULL DEFAULT 0"
        )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_publication_delivery_event (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            delivery_id INTEGER NOT NULL REFERENCES schedule_publication_delivery(delivery_id) ON DELETE RESTRICT,
            action TEXT NOT NULL CHECK(action IN ('pending', 'delivered', 'confirmed')),
            operator_name TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    delivery_event_sql = str(
        conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'schedule_publication_delivery_event'"
        ).fetchone()[0]
        or ""
    )
    if "'confirmed'" not in delivery_event_sql:
        conn.execute(
            """
            CREATE TABLE schedule_publication_delivery_event_migrated (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                delivery_id INTEGER NOT NULL REFERENCES schedule_publication_delivery(delivery_id) ON DELETE RESTRICT,
                action TEXT NOT NULL CHECK(action IN ('pending', 'delivered', 'confirmed')),
                operator_name TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            INSERT INTO schedule_publication_delivery_event_migrated(
                event_id, delivery_id, action, operator_name, note, created_at
            )
            SELECT event_id, delivery_id, action, operator_name, note, created_at
            FROM schedule_publication_delivery_event
            """
        )
        conn.execute("DROP TABLE schedule_publication_delivery_event")
        conn.execute(
            "ALTER TABLE schedule_publication_delivery_event_migrated RENAME TO schedule_publication_delivery_event"
        )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_schedule_publication_delivery_event
        ON schedule_publication_delivery_event(delivery_id, event_id DESC)
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_adjustment_request (
            request_id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE RESTRICT,
            request_kind TEXT NOT NULL CHECK(request_kind IN ('fill', 'swap')),
            publication_id INTEGER NOT NULL REFERENCES schedule_publication(publication_id) ON DELETE RESTRICT,
            execution_version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
            base_version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
            employee_a_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE RESTRICT,
            employee_b_id INTEGER REFERENCES employee(id) ON DELETE RESTRICT,
            origin_date TEXT,
            origin_shift_id INTEGER REFERENCES shift(id) ON DELETE RESTRICT,
            origin_position_name TEXT NOT NULL DEFAULT '',
            target_date TEXT NOT NULL,
            target_shift_id INTEGER NOT NULL REFERENCES shift(id) ON DELETE RESTRICT,
            target_position_name TEXT NOT NULL DEFAULT '',
            communication_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(communication_confirmed IN (0, 1)),
            note TEXT NOT NULL DEFAULT '',
            facts_fingerprint TEXT NOT NULL DEFAULT '',
            registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_schedule_adjustment_request_cycle_target
        ON schedule_adjustment_request(cycle_id, target_date, target_shift_id, request_id DESC)
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_adjustment_request_event (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id INTEGER NOT NULL REFERENCES schedule_adjustment_request(request_id) ON DELETE RESTRICT,
            action TEXT NOT NULL CHECK(action IN ('recorded', 'not_adopted', 'cancelled', 'applied')),
            result_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_schedule_adjustment_request_event
        ON schedule_adjustment_request_event(request_id, event_id DESC)
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rest_debt (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
            segment_start TEXT NOT NULL,
            segment_end TEXT NOT NULL,
            segment_type TEXT NOT NULL DEFAULT 'tail',
            expected_rest_days INTEGER NOT NULL DEFAULT 0,
            actual_rest_days INTEGER NOT NULL DEFAULT 0,
            owed_rest_days INTEGER NOT NULL DEFAULT 0,
            used_comp_rest_days INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open',
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(cycle_id, employee_id, segment_start, segment_end)
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rest_debt_detail (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rest_debt_id INTEGER NOT NULL REFERENCES rest_debt(id) ON DELETE CASCADE,
            debt_date TEXT,
            legacy_sequence INTEGER NOT NULL DEFAULT 0,
            repayment_request_id INTEGER REFERENCES schedule_request(id) ON DELETE SET NULL,
            repayment_cycle_id INTEGER REFERENCES schedule_cycle(id) ON DELETE SET NULL,
            repayment_date TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(rest_debt_id, debt_date, legacy_sequence)
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_rest_debt_detail_debt
        ON rest_debt_detail(rest_debt_id, debt_date)
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_rest_debt_detail_repayment
        ON rest_debt_detail(repayment_request_id)
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS fairness_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE RESTRICT,
            employee_code TEXT NOT NULL DEFAULT '',
            employee_name TEXT NOT NULL DEFAULT '',
            employee_status TEXT NOT NULL DEFAULT '',
            total_work_days INTEGER NOT NULL DEFAULT 0,
            weekend_work_days INTEGER NOT NULL DEFAULT 0,
            night_shift_count INTEGER NOT NULL DEFAULT 0,
            backup_assignment_count INTEGER NOT NULL DEFAULT 0,
            single_rest_count INTEGER NOT NULL DEFAULT 0,
            consecutive_work_max INTEGER NOT NULL DEFAULT 0,
            request_total INTEGER NOT NULL DEFAULT 0,
            request_satisfied INTEGER NOT NULL DEFAULT 0,
            request_satisfaction_rate REAL NOT NULL DEFAULT 100,
            rest_debt_delta INTEGER NOT NULL DEFAULT 0,
            rest_debt_cumulative INTEGER NOT NULL DEFAULT 0,
            burden_score REAL NOT NULL DEFAULT 0,
            fairness_score INTEGER NOT NULL DEFAULT 100,
            fairness_notes TEXT NOT NULL DEFAULT '[]',
            generated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(cycle_id, employee_id)
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_fairness_ledger_cycle
        ON fairness_ledger(cycle_id)
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_fairness_ledger_employee
        ON fairness_ledger(employee_id, cycle_id)
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_scorecard (
            cycle_id INTEGER PRIMARY KEY REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            scorecard_json TEXT NOT NULL,
            generated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_run_config (
            cycle_id INTEGER PRIMARY KEY REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            template_id TEXT NOT NULL DEFAULT 'balanced',
            template_name TEXT NOT NULL DEFAULT '平衡模式',
            template_snapshot_json TEXT NOT NULL DEFAULT '{}',
            rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
            policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
            position_scope_json TEXT NOT NULL DEFAULT '[]',
            backup_mode TEXT NOT NULL DEFAULT 'disabled',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_run_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
            template_id TEXT NOT NULL DEFAULT 'balanced',
            template_name TEXT NOT NULL DEFAULT '平衡模式',
            template_snapshot_json TEXT NOT NULL DEFAULT '{}',
            rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
            policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
            position_scope_json TEXT NOT NULL DEFAULT '[]',
            backup_mode TEXT NOT NULL DEFAULT 'disabled',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    run_config_columns = _table_columns(conn, "schedule_run_config")
    if "policy_snapshot_json" not in run_config_columns:
        conn.execute("ALTER TABLE schedule_run_config ADD COLUMN policy_snapshot_json TEXT NOT NULL DEFAULT '{}'")
        run_config_columns.add("policy_snapshot_json")
    if "position_scope_json" not in run_config_columns:
        conn.execute("ALTER TABLE schedule_run_config ADD COLUMN position_scope_json TEXT NOT NULL DEFAULT '[]'")
        run_config_columns.add("position_scope_json")
    if "backup_mode" not in run_config_columns:
        conn.execute("ALTER TABLE schedule_run_config ADD COLUMN backup_mode TEXT NOT NULL DEFAULT 'disabled'")
    run_history_columns = _table_columns(conn, "schedule_run_history")
    if "policy_snapshot_json" not in run_history_columns:
        conn.execute("ALTER TABLE schedule_run_history ADD COLUMN policy_snapshot_json TEXT NOT NULL DEFAULT '{}'")
        run_history_columns.add("policy_snapshot_json")
    if "position_scope_json" not in run_history_columns:
        conn.execute("ALTER TABLE schedule_run_history ADD COLUMN position_scope_json TEXT NOT NULL DEFAULT '[]'")
        run_history_columns.add("position_scope_json")
    if "backup_mode" not in run_history_columns:
        conn.execute("ALTER TABLE schedule_run_history ADD COLUMN backup_mode TEXT NOT NULL DEFAULT 'disabled'")

    for rule in DEFAULT_RULES:
        conn.execute(
            """
            INSERT OR IGNORE INTO rule_config(rule_key, is_enabled, params_json, weight)
            VALUES(?, ?, ?, ?)
            """,
            (
                rule.rule_key,
                1 if rule.is_enabled else 0,
                json.dumps(rule.params, ensure_ascii=False),
                rule.weight,
            ),
        )
    conn.execute(
        """
        UPDATE rule_config
        SET is_enabled = 0, updated_at = CURRENT_TIMESTAMP
        WHERE rule_key IN ('H09', 'H10', 'S05', 'S06', 'S07') AND is_enabled <> 0
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS excel_template_profile (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            sheet_name TEXT NOT NULL DEFAULT '',
            title_row INTEGER NOT NULL DEFAULT 1,
            date_row INTEGER NOT NULL DEFAULT 1,
            weekday_row INTEGER NOT NULL DEFAULT 2,
            employee_start_row INTEGER NOT NULL DEFAULT 3,
            employee_key_column TEXT NOT NULL DEFAULT 'A',
            employee_name_column TEXT NOT NULL DEFAULT 'A',
            employee_alias_column TEXT NOT NULL DEFAULT '',
            skill_column TEXT NOT NULL DEFAULT '',
            group_column TEXT NOT NULL DEFAULT '',
            schedule_start_column TEXT NOT NULL DEFAULT '',
            schedule_end_column TEXT NOT NULL DEFAULT '',
            stat_column TEXT NOT NULL DEFAULT '',
            remark_column TEXT NOT NULL DEFAULT '',
            token_mapping_json TEXT NOT NULL DEFAULT '{}',
            style_json TEXT NOT NULL DEFAULT '{}',
            is_builtin INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(name, kind)
        )
        """
    )


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    return {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


def _migrate_flat_master_data(conn: sqlite3.Connection) -> None:
    employee_columns = _table_columns(conn, "employee")
    if "alias" not in employee_columns:
        conn.execute("ALTER TABLE employee ADD COLUMN alias TEXT NOT NULL DEFAULT ''")
        employee_columns.add("alias")

    if {"level1_position", "level2_position", "primary_position"} <= employee_columns:
        conn.execute(
            """
            UPDATE employee
            SET primary_position =
                CASE
                    WHEN TRIM(COALESCE(level1_position, '')) <> ''
                     AND TRIM(COALESCE(level2_position, '')) <> ''
                        THEN TRIM(level1_position) || '-' || TRIM(level2_position)
                    ELSE TRIM(COALESCE(level1_position, '')) || TRIM(COALESCE(level2_position, ''))
                END
            WHERE TRIM(COALESCE(primary_position, '')) = ''
              AND (
                  TRIM(COALESCE(level1_position, '')) <> ''
                  OR TRIM(COALESCE(level2_position, '')) <> ''
              )
            """
        )

    position_columns = _table_columns(conn, "position")
    if {"level1_name", "level2_name"} & position_columns:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS position_flat_migration (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                position_name TEXT NOT NULL UNIQUE,
                default_cpd REAL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO position_flat_migration(
                position_name, default_cpd, is_active, created_at, updated_at
            )
            SELECT TRIM(position_name),
                   MAX(default_cpd),
                   MAX(is_active),
                   MIN(created_at),
                   MAX(updated_at)
            FROM position
            WHERE TRIM(COALESCE(position_name, '')) <> ''
            GROUP BY TRIM(position_name)
            """
        )
        conn.execute("DROP TABLE position")
        conn.execute("ALTER TABLE position_flat_migration RENAME TO position")

    conn.execute(
        """
        DELETE FROM import_mapping
        WHERE target_field IN (
            'level1_position',
            'level2_position',
            'level1_name',
            'level2_name',
            'backup_positions'
        )
        """
    )

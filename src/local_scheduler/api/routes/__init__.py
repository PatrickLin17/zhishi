from .attendance import register_attendance_routes
from .duty_rosters import register_duty_roster_routes
from .master_data import register_master_data_routes
from .schedule_adjustments import register_schedule_adjustment_routes
from .schedule_candidate_batches import register_schedule_candidate_batch_routes
from .schedule_fairness import register_rest_debt_routes, register_schedule_fairness_routes
from .schedule_jobs import register_schedule_job_routes
from .schedule_publications import register_schedule_publication_routes
from .schedule_requests import register_schedule_request_routes
from .schedule_versions import register_schedule_version_routes
from .staffing_comparisons import register_staffing_comparison_routes

__all__ = [
    "register_attendance_routes",
    "register_duty_roster_routes",
    "register_master_data_routes",
    "register_schedule_adjustment_routes",
    "register_schedule_candidate_batch_routes",
    "register_rest_debt_routes",
    "register_schedule_fairness_routes",
    "register_schedule_job_routes",
    "register_schedule_publication_routes",
    "register_schedule_request_routes",
    "register_schedule_version_routes",
    "register_staffing_comparison_routes",
]

import { CaretDown, CaretLeft, CaretRight, CaretUp } from "@phosphor-icons/react";
import { ConfigProvider, Table, theme, type TableColumnsType, type ThemeConfig } from "antd";
import zhCN from "antd/locale/zh_CN";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { AnyRow, ImportPreflightReport } from "../../types";
import { rowValue } from "../../utils/rows";

const categories = [
  ["unknown_employees", "未知员工"],
  ["unknown_positions", "未知岗位"],
  ["unknown_shifts", "未知班次"],
  ["invalid_dates", "日期错误"],
  ["invalid_cells", "单元格问题"],
  ["duplicate_records", "重复记录"],
] as const;

type IssueRow = { key: string; category: string; label: string; source: AnyRow };

function readTheme(): ThemeConfig {
  const root = document.documentElement;
  const styles = getComputedStyle(root);
  const color = (name: string) => styles.getPropertyValue(`--color-${name}`).trim();
  return {
    algorithm: root.dataset.theme === "dark" ? theme.darkAlgorithm : theme.defaultAlgorithm,
    token: {
      colorPrimary: color("primary"), colorText: color("text"),
      colorTextSecondary: color("text-secondary"), colorTextDisabled: color("text-subtle"),
      colorBgContainer: color("surface-raised"), colorBgElevated: color("surface-raised"),
      colorBorder: color("border"), colorBorderSecondary: color("border-soft"),
      fontFamily: styles.fontFamily, fontSize: 12, fontWeightStrong: 700, borderRadius: 8,
      motionEaseOut: "cubic-bezier(0.23, 1, 0.32, 1)",
    },
    components: { Table: {
      headerBg: color("table-header"), headerColor: color("text-secondary"),
      rowHoverBg: color("table-hover"), cellPaddingBlockSM: 10, cellPaddingInlineSM: 12,
    } },
  };
}

function field(row: IssueRow, name: string) {
  const value = rowValue(row.source, name);
  return value ? <span className="import-issue-value">{value}</span> : <span className="import-issue-missing">未提供</span>;
}

const columns: TableColumnsType<IssueRow> = [
  {
    title: "原始行号", key: "row_number", width: 112,
    render: (_, row) => field(row, "row_number"),
    sorter: (a, b) => {
      const left = rowValue(a.source, "row_number");
      const right = rowValue(b.source, "row_number");
      if (!left || !right) return left ? -1 : right ? 1 : 0;
      return left.localeCompare(right, "zh-CN", { numeric: true });
    },
    sortIcon: ({ sortOrder }) => <span className="import-issue-sort" aria-hidden="true">
      <CaretUp size={10} weight={sortOrder === "ascend" ? "fill" : "regular"} />
      <CaretDown size={10} weight={sortOrder === "descend" ? "fill" : "regular"} />
    </span>,
    showSorterTooltip: false,
  },
  { title: "类别", dataIndex: "label", width: 108 },
  { title: "内容", key: "value", width: 200, render: (_, row) => field(row, "value") },
  { title: "原因", key: "message", width: 240, render: (_, row) => field(row, "message") },
  { title: "建议", key: "suggestion", width: 260, render: (_, row) => field(row, "suggestion") },
];

export function ImportIssueTable({ report }: { report: ImportPreflightReport }) {
  const [category, setCategory] = useState("");
  const [page, setPage] = useState(1);
  const [tableTheme, setTableTheme] = useState(readTheme);
  const container = useRef<HTMLElement>(null);
  const headingId = useId();
  // Keep each returned occurrence, including identical records and missing locations.
  const rows = useMemo(() => categories.flatMap(([key, label]) => report[key].map((source, index) => ({
    key: `${key}-${index}`, category: key, label, source,
  }))), [report]);
  const visibleRows = useMemo(() => rows.filter((row) => !category || row.category === category), [rows, category]);

  useEffect(() => {
    const observer = new MutationObserver(() => setTableTheme(readTheme()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  if (!rows.length) return null;
  return <section className="import-issue-table" ref={container} aria-labelledby={headingId}>
    <h4 id={headingId}>问题明细</h4>
    <div className="import-issue-filters" role="group" aria-label="按问题类别筛选">
      {[["", "全部类别"], ...categories].map(([key, label]) => <button
        type="button" key={key} className="button quiet" aria-pressed={category === key}
        onClick={() => { setCategory(key); setPage(1); }}
      >{label}</button>)}
    </div>
    <ConfigProvider locale={zhCN} theme={tableTheme}>
      <Table<IssueRow>
        size="small" columns={columns} dataSource={visibleRows} rowKey="key" tableLayout="fixed"
        scroll={{ x: 920 }}
        sticky={{ getContainer: () => container.current?.closest<HTMLElement>(".dialog-scroll-content") || window }}
        locale={{ emptyText: "该类别没有已返回的问题", triggerAsc: "按原始行号升序", triggerDesc: "按原始行号降序", cancelSort: "恢复报告顺序" }}
        pagination={{
          current: page, pageSize: 20, showSizeChanger: false, hideOnSinglePage: true,
          itemRender: (_, type, original) => type === "prev" ? <CaretLeft aria-label="上一页" /> : type === "next" ? <CaretRight aria-label="下一页" /> : original,
        }}
        onChange={(pagination) => setPage(pagination.current || 1)}
      />
    </ConfigProvider>
    <p className="import-issue-note">明细保留报告中的提醒与问题；是否可导入以上方预检结论为准。未提供的行号请结合原因检查源文件。</p>
  </section>;
}

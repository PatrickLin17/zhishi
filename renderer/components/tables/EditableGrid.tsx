import { formatDate } from "../../utils/date";
import { DateFormatContext } from "../../contexts";
import { ArrowDown, ArrowsDownUp as ArrowDownUp, ArrowUp, ArrowCounterClockwise as RotateCcw, Trash as Trash2 } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { Fragment, type ComponentProps, type ReactNode, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { AnyRow, ColumnDef, SortState } from "../../types";
import { GlassMultiSelect } from "../controls/GlassMultiSelect";
import { GlassSelect } from "../controls/GlassSelect";
import { BooleanSwitch } from "../controls/BooleanSwitch";
import { ColorSwatchField } from "../controls/ColorSwatchField";
import { NumericInput } from "../controls/NumericInput";
import { booleanLabel, compareCellValues, optionsWithValues, rowValue, sortCellValue, splitMultiValue, truthyCell, updateCell } from "../../utils/rows";

export type EditableGridEditorContext = {
  row: AnyRow;
  column: ColumnDef;
  value: string;
  index: number;
  ariaLabel: string;
  onChange: (value: string) => void;
};

type GridRowProps = Pick<ComponentProps<"tr">, "aria-label" | "className" | "onClick" | "onContextMenu" | "onKeyDown" | "tabIndex"> & {
  animateRowLayout: boolean;
  rowLayoutDuration: number;
  children: ReactNode;
};

function GridRow({
  animateRowLayout,
  rowLayoutDuration,
  children,
  ...props
}: GridRowProps) {
  if (!animateRowLayout) return <tr {...props}>{children}</tr>;
  return (
    <motion.tr
      {...props}
      layout="position"
      transition={{ layout: { duration: rowLayoutDuration, ease: [0.16, 1, 0.3, 1] } }}
    >
      {children}
    </motion.tr>
  );
}

export function EditableGrid({
  columns,
  rows,
  setRows,
  editingEnabled = true,
  emptyLabel = "暂无数据",
  filteredEmptyLabel,
  loading = false,
  loadingLabel = "正在读取数据",
  errorMessage,
  onRetry,
  compact = false,
  disableColumnResize = false,
  renderColumnResizeHandle,
  tableId,
  renderCell,
  renderEditor,
  renderHeader,
  shellClassName = "",
  sortable = true,
  getRowKey,
  getRowClassName,
  getColumnClassName,
  getCellClassName,
  renderAfterRow,
  onRowClick,
  onCellClick,
  filterRows,
  resultFeedbackKey: _resultFeedbackKey,
  animateRowLayout = false,
  rowLayoutDuration = 0.24,
  resetSortKey,
  onSortStateChange,
  selection,
}: {
  columns: ColumnDef[];
  rows: AnyRow[];
  setRows?: (rows: AnyRow[]) => void;
  emptyLabel?: string;
  filteredEmptyLabel?: string;
  loading?: boolean;
  loadingLabel?: string;
  errorMessage?: string;
  onRetry?: () => void;
  compact?: boolean;
  disableColumnResize?: boolean;
  renderColumnResizeHandle?: (column: ColumnDef, index: number) => React.ReactNode;
  editingEnabled?: boolean;
  tableId?: string;
  renderCell?: (row: AnyRow, column: ColumnDef, value: string, index: number) => React.ReactNode | undefined;
  renderEditor?: (context: EditableGridEditorContext) => React.ReactNode | undefined;
  renderHeader?: (column: ColumnDef) => React.ReactNode | undefined;
  shellClassName?: string;
  sortable?: boolean;
  getRowKey?: (row: AnyRow, index: number) => string;
  getRowClassName?: (row: AnyRow, index: number) => string;
  getColumnClassName?: (column: ColumnDef, index: number) => string;
  getCellClassName?: (row: AnyRow, column: ColumnDef, value: string, index: number) => string;
  renderAfterRow?: (row: AnyRow, index: number, columnSpan: number) => React.ReactNode;
  onRowClick?: (row: AnyRow, index: number) => void;
  onCellClick?: (row: AnyRow, column: ColumnDef, value: string, index: number) => void;
  filterRows?: (row: AnyRow, index: number) => boolean;
  resultFeedbackKey?: string | number;
  animateRowLayout?: boolean;
  rowLayoutDuration?: number;
  resetSortKey?: string | number;
  onSortStateChange?: (sortState: SortState | null) => void;
  selection?: {
    getRowKey: (row: AnyRow, index: number) => string;
    onDeleteSelected: (rows: AnyRow[]) => void;
    onSelectionChange?: (rows: AnyRow[]) => void;
    hideToolbar?: boolean;
    allowContextDelete?: boolean;
  };
}) {
  // Editing is opt-in per surface: a page can keep the grid read-only until the
  // user asks to edit, so a dense table does not look like a form by default.
  const editable = Boolean(setRows) && editingEnabled;
  const dateFormat = useContext(DateFormatContext);
  const tableIdentity = tableId ?? columns.map((column) => column.key).join("-");
  const storageKey = `scheduler:table-widths:${tableIdentity}`;
  const [widths, setWidths] = useState<Record<string, number>>(() => {
    try {
      return JSON.parse(window.localStorage.getItem(storageKey) || "{}") as Record<string, number>;
    } catch {
      return {};
    }
  });
  const [sortState, setSortState] = useState<SortState | null>(null);
  const [isHorizontallyScrolled, setIsHorizontallyScrolled] = useState(false);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(() => new Set());
  const [lastSelectedIndex, setLastSelectedIndex] = useState<number | null>(null);
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; keys: string[] } | null>(null);
  const [bodyRevealing, setBodyRevealing] = useState(false);
  const hadRowsRef = useRef(false);
  const shellRef = useRef<HTMLDivElement | null>(null);
  // A horizontally scrollable shell is itself a scroll container, which pins
  // `position: sticky` headers to the shell instead of the page. Tables that fit
  // the available width drop that scroller so their header can stick to the page.
  const [flatShell, setFlatShell] = useState(false);
  const [headerStuck, setHeaderStuck] = useState(false);
  const reportedSelectionRef = useRef<string | null>(null);
  const reportedRowsRef = useRef<AnyRow[] | null>(null);
  useEffect(() => {
    if (disableColumnResize) return;
    window.localStorage.setItem(storageKey, JSON.stringify(widths));
  }, [disableColumnResize, storageKey, widths]);
  useEffect(() => {
    if (!contextMenu) return;
    const close = (event: PointerEvent | KeyboardEvent) => {
      if (event.type === "pointerdown" && event.target instanceof Element && event.target.closest(".table-context-menu")) return;
      setContextMenu(null);
    };
    window.addEventListener("pointerdown", close);
    window.addEventListener("keydown", close);
    return () => {
      window.removeEventListener("pointerdown", close);
      window.removeEventListener("keydown", close);
    };
  }, [contextMenu]);
  useLayoutEffect(() => {
    if (resetSortKey === undefined) return;
    setSortState(null);
  }, [resetSortKey]);
  useEffect(() => {
    onSortStateChange?.(sortState);
  }, [onSortStateChange, sortState]);
  const filteredRows = useMemo(
    () => rows
      .map((row, originalIndex) => ({ row, originalIndex }))
      .filter(({ row, originalIndex }) => !filterRows || filterRows(row, originalIndex)),
    [filterRows, rows],
  );
  const visibleRows = useMemo(() => {
    const indexedRows = [...filteredRows];
    if (!sortState) return indexedRows;
    const column = columns.find((candidate) => candidate.key === sortState.key);
    if (!column) return indexedRows;
    return indexedRows.sort((left, right) => {
      const leftValue = sortCellValue(left.row, column);
      const rightValue = sortCellValue(right.row, column);
      const leftEmpty = leftValue === undefined || leftValue === null || leftValue === "";
      const rightEmpty = rightValue === undefined || rightValue === null || rightValue === "";
      if (leftEmpty || rightEmpty) return leftEmpty === rightEmpty ? 0 : leftEmpty ? 1 : -1;
      const comparison = compareCellValues(leftValue, rightValue, column);
      return sortState.direction === "asc" ? comparison : -comparison;
    });
  }, [columns, filteredRows, sortState]);
  const rowSelectionKey = useCallback(
    (row: AnyRow, originalIndex: number) => selection ? `${selection.getRowKey(row, originalIndex)}@@${originalIndex}` : "",
    [selection],
  );
  const selectedRows = useMemo(
    () => selection ? rows.filter((row, index) => selectedKeys.has(rowSelectionKey(row, index))) : [],
    [rows, rowSelectionKey, selectedKeys, selection],
  );
  useLayoutEffect(() => {
    const shell = shellRef.current;
    if (!shell) return undefined;
    const measure = () => {
      const table = shell.querySelector("table");
      if (!table) return;
      const fits = table.scrollWidth <= shell.clientWidth + 1;
      setFlatShell((current) => (current === fits ? current : fits));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(shell);
    const table = shell.querySelector("table");
    if (table) observer.observe(table);
    return () => observer.disconnect();
  }, [widths, columns.length]);

  // Sticky headers only exist once the shell stops being a scroll container, so
  // this tracks the page scroll and marks the shell while its header is pinned.
  useLayoutEffect(() => {
    const shell = shellRef.current;
    if (!shell || !flatShell) {
      setHeaderStuck(false);
      return undefined;
    }
    let scroller: HTMLElement | null = shell.parentElement;
    while (scroller) {
      const style = window.getComputedStyle(scroller);
      if (/(auto|scroll)/.test(style.overflowY)) break;
      scroller = scroller.parentElement;
    }
    if (!scroller) return undefined;
    let frame = 0;
    const measure = () => {
      frame = 0;
      const stuck = shell.getBoundingClientRect().top < scroller!.getBoundingClientRect().top - 0.5;
      setHeaderStuck((current) => (current === stuck ? current : stuck));
    };
    const schedule = () => {
      if (!frame) frame = window.requestAnimationFrame(measure);
    };
    scroller.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    measure();
    return () => {
      scroller?.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [flatShell]);

  // Data arrival is a state change worth acknowledging: the body fades in once
  // when rows replace the loading/empty placeholder, never while editing.
  useEffect(() => {
    const hasRows = visibleRows.length > 0;
    if (hasRows && !hadRowsRef.current) {
      setBodyRevealing(true);
      const timer = window.setTimeout(() => setBodyRevealing(false), 220);
      hadRowsRef.current = true;
      return () => window.clearTimeout(timer);
    }
    hadRowsRef.current = hasRows;
    return undefined;
  }, [visibleRows.length]);

  useEffect(() => {
    if (!selection) return;
    const validKeys = new Set(rows.map((row, index) => rowSelectionKey(row, index)));
    setSelectedKeys((current) => {
      const next = new Set([...current].filter((key) => validKeys.has(key)));
      return next.size === current.size ? current : next;
    });
    setContextMenu((current) => current && current.keys.every((key) => validKeys.has(key)) ? current : null);
  }, [rows, rowSelectionKey, selection]);
  useEffect(() => {
    if (!selection?.onSelectionChange) {
      reportedSelectionRef.current = null;
      reportedRowsRef.current = null;
      return;
    }
    const signature = [...selectedKeys].sort().join("|");
    if (reportedSelectionRef.current === signature && reportedRowsRef.current === rows) return;
    reportedSelectionRef.current = signature;
    reportedRowsRef.current = rows;
    selection.onSelectionChange(selectedRows);
  }, [rows, selectedKeys, selectedRows, selection]);
  const gridRowKey = useCallback(
    (row: AnyRow, originalIndex: number) => getRowKey?.(row, originalIndex) || String(row.id ?? originalIndex),
    [getRowKey],
  );
  function toggleSort(column: ColumnDef) {
    if (!sortable || column.sortable === false) return;
    setSortState((current) => current?.key === column.key && current.direction === "asc"
      ? { key: column.key, direction: "desc" }
      : { key: column.key, direction: "asc" });
  }
  function resetWidth(key: string) {
    setWidths((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
  }
  function beginResize(event: React.PointerEvent<HTMLButtonElement>, key: string) {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = event.currentTarget.parentElement?.getBoundingClientRect().width ?? 120;
    const onMove = (moveEvent: PointerEvent) => {
      setWidths((current) => ({ ...current, [key]: Math.max(92, Math.round(startWidth + moveEvent.clientX - startX)) }));
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }
  const visibleKeys = selection ? visibleRows.map(({ row, originalIndex }) => rowSelectionKey(row, originalIndex)) : [];
  const allVisibleSelected = visibleKeys.length > 0 && visibleKeys.every((key) => selectedKeys.has(key));
  function toggleAllSelection() {
    if (!selection) return;
    setSelectedKeys((current) => {
      const next = new Set(current);
      if (allVisibleSelected) visibleKeys.forEach((key) => next.delete(key));
      else visibleKeys.forEach((key) => next.add(key));
      return next;
    });
  }
  function toggleRowSelection(event: React.ChangeEvent<HTMLInputElement>, visibleIndex: number, key: string) {
    setSelectedKeys((current) => {
      const next = new Set(current);
      if ((event.nativeEvent as MouseEvent).shiftKey && lastSelectedIndex !== null) {
        const start = Math.min(lastSelectedIndex, visibleIndex);
        const end = Math.max(lastSelectedIndex, visibleIndex);
        for (let index = start; index <= end; index += 1) next.add(visibleKeys[index]);
      } else if (event.target.checked) {
        next.add(key);
      } else {
        next.delete(key);
      }
      return next;
    });
    setLastSelectedIndex(visibleIndex);
  }
  function openRowContextMenu(event: React.MouseEvent<HTMLTableRowElement>, row: AnyRow, originalIndex: number) {
    if (!selection || selection.allowContextDelete === false) return;
    event.preventDefault();
    const keys = [rowSelectionKey(row, originalIndex)];
    setSelectedKeys(new Set(keys));
    setContextMenu({ x: Math.min(event.clientX, window.innerWidth - 172), y: Math.min(event.clientY, window.innerHeight - 46), keys });
  }
  function deleteContextSelection() {
    if (!selection || !contextMenu) return;
    const keys = new Set(contextMenu.keys);
    selection.onDeleteSelected(rows.filter((row, index) => keys.has(rowSelectionKey(row, index))));
    setSelectedKeys((current) => new Set([...current].filter((key) => !keys.has(key))));
    setContextMenu(null);
  }
  function deleteSelectedRows() {
    if (!selection || !selectedKeys.size) return;
    const keys = new Set(selectedKeys);
    selection.onDeleteSelected(rows.filter((row, index) => keys.has(rowSelectionKey(row, index))));
    setSelectedKeys(new Set());
    setLastSelectedIndex(null);
  }
  return (
    <div className="table-workspace" aria-busy={loading}>
      <AnimatePresence initial={false}>
      {selection && !selection.hideToolbar && selectedKeys.size > 0 && (
        <motion.div
          className="table-selection-toolbar"
          initial={{ opacity: 0, y: -3, scale: 0.985 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: -3, scale: 0.985 }}
          transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
        >
          <span>已选 <strong>{selectedKeys.size}</strong> 条</span>
          <button type="button" className="table-delete-selected" onClick={deleteSelectedRows}>
            <Trash2 size={15} />删除所选
          </button>
        </motion.div>
      )}
      </AnimatePresence>
      {errorMessage && rows.length > 0 && (
        <div className="table-read-error" role="alert">
          <span>{errorMessage}</span>
          {onRetry && <button type="button" onClick={onRetry}>重新读取</button>}
        </div>
      )}
      <div
        className={["table-shell", "scroll-region", compact ? "compact" : "", isHorizontallyScrolled ? "table-scrolled-x" : "", flatShell ? "table-shell-flat" : "", headerStuck ? "header-stuck" : "", "resizable-table", shellClassName].filter(Boolean).join(" ")}
        ref={shellRef}
        tabIndex={0}
        role="region"
        aria-label="数据表"
        onScroll={(event) => {
          const next = event.currentTarget.scrollLeft > 0;
          setIsHorizontallyScrolled((current) => current === next ? current : next);
        }}
      >
      <table>
        <colgroup>
          {selection && <col className="selection-column" />}
          {columns.map((column, columnIndex) => <col key={column.key} className={getColumnClassName?.(column, columnIndex)} style={!disableColumnResize && !renderColumnResizeHandle && widths[column.key] ? { width: widths[column.key] } : undefined} />)}
        </colgroup>
        <thead>
          <tr>
            {selection && <th className="selection-cell"><input type="checkbox" aria-label="全选当前表格记录" checked={allVisibleSelected} onChange={toggleAllSelection} /></th>}
            {columns.map((column, columnIndex) => {
              const currentSort = sortState?.key === column.key ? sortState.direction : null;
              const SortIcon = currentSort === "asc" ? ArrowUp : currentSort === "desc" ? ArrowDown : ArrowDownUp;
              return (
                <th key={column.key} className={getColumnClassName?.(column, columnIndex)} aria-sort={currentSort === "asc" ? "ascending" : currentSort === "desc" ? "descending" : "none"}>
                  <button
                    type="button"
                    className={["sort-button", !sortable || column.sortable === false ? "disabled" : "", currentSort ? "is-sorted" : ""].filter(Boolean).join(" ")}
                    onClick={() => toggleSort(column)}
                    disabled={!sortable || column.sortable === false}
                    title={!sortable || column.sortable === false ? undefined : `按${column.label}${currentSort === "asc" ? "降序" : "升序"}排序`}
                  >
                    <span>{renderHeader?.(column) ?? column.label}</span>
                    {sortable && column.sortable !== false && <span className="sort-indicator" aria-hidden="true"><SortIcon size={14} strokeWidth={2.2} /></span>}
                  </button>
                  {columnIndex === columns.length - 1 && sortState && sortable && <button type="button" className="table-reset-sort" onClick={() => setSortState(null)} aria-label="恢复默认排序" title="恢复默认排序"><RotateCcw size={14} /></button>}
                  {renderColumnResizeHandle
                    ? renderColumnResizeHandle(column, columnIndex)
                    : !disableColumnResize && <button type="button" className="column-resize-handle" aria-label={`调整${column.label}列宽`} onPointerDown={(event) => beginResize(event, column.key)} onDoubleClick={() => resetWidth(column.key)} title="拖动调整列宽；双击恢复自适应宽度" />}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody className={bodyRevealing ? "table-body-revealing" : undefined}>
          {loading ? (
            <>
              {Array.from({ length: 4 }, (_, rowIndex) => (
                <tr key={`skeleton-${rowIndex}`} className="grid-skeleton-row" aria-hidden="true">
                  {selection && (
                    <td className="selection-cell">
                      <span className="grid-skeleton-bar" style={{ width: "14px" }} />
                    </td>
                  )}
                  {columns.map((column, columnIndex) => (
                    <td key={column.key}>
                      <span
                        className="grid-skeleton-bar"
                        style={{ width: `${38 + ((rowIndex * 13 + columnIndex * 17) % 42)}%` }}
                      />
                    </td>
                  ))}
                </tr>
              ))}
              <tr className="sr-only">
                <td colSpan={columns.length + (selection ? 1 : 0)}>{loadingLabel}</td>
              </tr>
            </>
          ) : errorMessage && rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length + (selection ? 1 : 0)} className="empty-cell table-read-error-cell" role="alert">
                <span>{errorMessage}</span>
                {onRetry && <button type="button" onClick={onRetry}>重新读取</button>}
              </td>
            </tr>
          ) : visibleRows.length === 0 ? (
            <tr>
              <td colSpan={columns.length + (selection ? 1 : 0)} className="empty-cell">
                {rows.length > 0 && filteredEmptyLabel ? filteredEmptyLabel : emptyLabel}
              </td>
            </tr>
          ) : (
            visibleRows.map(({ row, originalIndex }, visibleIndex) => (
              <Fragment key={gridRowKey(row, originalIndex)}>
              <GridRow
                animateRowLayout={animateRowLayout}
                rowLayoutDuration={rowLayoutDuration}
                className={[
                  getRowClassName?.(row, originalIndex),
                  selection && selectedKeys.has(rowSelectionKey(row, originalIndex)) ? "grid-row-selected" : "",
                ].filter(Boolean).join(" ")}
                onClick={() => onRowClick?.(row, originalIndex)}
                tabIndex={onRowClick ? 0 : undefined}
                aria-label={onRowClick ? `查看第 ${visibleIndex + 1} 条记录详情` : undefined}
                onKeyDown={onRowClick ? (event) => {
                  if (event.key !== "Enter" && event.key !== " ") return;
                  event.preventDefault();
                  onRowClick(row, originalIndex);
                } : undefined}
                onContextMenu={(event) => openRowContextMenu(event, row, originalIndex)}
              >
                {selection && <td className="selection-cell"><input type="checkbox" aria-label={`选择第${visibleIndex + 1}条记录`} checked={selectedKeys.has(rowSelectionKey(row, originalIndex))} onChange={(event) => toggleRowSelection(event, visibleIndex, rowSelectionKey(row, originalIndex))} /></td>}
                {columns.map((column) => {
                  const value = rowValue(row, column.key);
                  const options = column.options ?? [];
                  const currentValues = column.type === "multi-select" ? splitMultiValue(value) : value ? [value] : [];
                  const cellOptions = optionsWithValues(options, currentValues);
                  const isEditableCell = editable && !column.readOnly;
                  const customCell = renderCell?.(row, column, value, originalIndex);
                  const customClassName = getCellClassName?.(row, column, value, originalIndex) || "";
                  const colorValue = (value || "#1677FF").toUpperCase();
                  const numericValue = column.type === "number" && value !== "" ? Number(value) : null;
                  const validationMessage = column.type === "number" && value !== "" && !Number.isFinite(numericValue)
                    ? "请输入有效数字"
                    : numericValue !== null && column.min !== undefined && numericValue < column.min
                      ? `不能小于 ${column.min}`
                      : numericValue !== null && column.max !== undefined && numericValue > column.max
                        ? `不能大于 ${column.max}`
                        : "";
                  const controlLabel = `${column.label}，第 ${visibleIndex + 1} 条记录`;
                  const validationId = `grid-validation-${tableId || "table"}-${originalIndex}-${column.key}`;
                  const customEditor = isEditableCell ? renderEditor?.({
                    row,
                    column,
                    value,
                    index: originalIndex,
                    ariaLabel: controlLabel,
                    onChange: (nextValue) => setRows?.(updateCell(rows, originalIndex, column.key, nextValue)),
                  }) : undefined;
                  return (
                    <td
                      key={column.key}
                      className={`${isEditableCell ? "cell-editable" : "cell-readonly"}${validationMessage ? " cell-invalid" : ""}${onCellClick ? " cell-clickable" : ""}${customClassName ? ` ${customClassName}` : ""}`}
                      onClick={onCellClick ? (event) => {
                        event.stopPropagation();
                        onCellClick(row, column, value, originalIndex);
                      } : undefined}
                    >
                      {customCell !== undefined ? customCell : customEditor !== undefined ? customEditor : isEditableCell && column.type === "boolean" ? (
                        <BooleanSwitch
                          value={value}
                          ariaLabel={controlLabel}
                          onChange={(nextValue) => setRows?.(updateCell(rows, originalIndex, column.key, nextValue))}
                        />
                      ) : isEditableCell && column.type === "select" ? (
                        <GlassSelect
                          className="cell-select"
                          value={value}
                          options={cellOptions}
                          placeholder={column.placeholder ?? "请选择"}
                          ariaLabel={controlLabel}
                          onChange={(nextValue) => setRows?.(updateCell(rows, originalIndex, column.key, nextValue))}
                        />
                      ) : isEditableCell && column.type === "multi-select" ? (
                        <GlassMultiSelect
                          value={value}
                          options={cellOptions}
                          placeholder={column.placeholder ?? "请选择"}
                          ariaLabel={controlLabel}
                          onChange={(nextValue) => setRows?.(updateCell(rows, originalIndex, column.key, nextValue))}
                        />
                      ) : isEditableCell && column.type === "color" ? (
                        <ColorSwatchField
                          value={colorValue}
                          ariaLabel={column.label}
                          onChange={(next) => setRows?.(updateCell(rows, originalIndex, column.key, next))}
                        />
                      ) : isEditableCell && column.type === "number" ? (
                        <div className="cell-editor">
                          <NumericInput
                            value={value}
                            min={column.min}
                            max={column.max}
                            step={column.step}
                            placeholder={column.placeholder}
                            aria-label={controlLabel}
                            aria-invalid={validationMessage ? true : undefined}
                            aria-describedby={validationMessage ? validationId : undefined}
                            onValueChange={(nextValue) => setRows?.(updateCell(rows, originalIndex, column.key, nextValue))}
                          />
                          {validationMessage && <small id={validationId} className="cell-validation-message" aria-live="polite">{validationMessage}</small>}
                        </div>
                      ) : isEditableCell ? (
                        <div className="cell-editor">
                          <input
                            type={column.type === "date" ? "date" : "text"}
                            value={value}
                            min={column.min}
                            max={column.max}
                            step={column.step}
                            placeholder={column.placeholder}
                            aria-label={controlLabel}
                            aria-invalid={validationMessage ? true : undefined}
                            aria-describedby={validationMessage ? validationId : undefined}
                            onChange={(event) => setRows?.(updateCell(rows, originalIndex, column.key, event.target.value))}
                          />
                          {validationMessage && <small id={validationId} className="cell-validation-message" aria-live="polite">{validationMessage}</small>}
                        </div>
                      ) : column.readOnlyHint ? (
                        <span className="readonly-cell-copy" title={column.readOnlyHint}>
                          <strong>{value || "保存后生成"}</strong>
                          <small>{column.readOnlyHint}</small>
                        </span>
                      ) : column.type === "boolean" ? (
                        <span className={truthyCell(value) ? "status-chip on" : "status-chip"}>{booleanLabel(value)}</span>
                      ) : column.type === "color" && value ? (
                        <span className="color-chip">
                          <i style={{ background: value }} />
                          {value}
                        </span>
                      ) : column.type === "date" ? (
                        formatDate(value, dateFormat)
                      ) : (
                        value
                      )}
                    </td>
                  );
                })}
              </GridRow>
              {renderAfterRow?.(row, originalIndex, columns.length + (selection ? 1 : 0))}
              </Fragment>
            ))
          )}
        </tbody>
      </table>
      {contextMenu && selection?.allowContextDelete !== false && (
        <div className="table-context-menu" style={{ left: contextMenu.x, top: contextMenu.y }} role="menu">
          <button type="button" role="menuitem" onClick={deleteContextSelection}><Trash2 size={15} />删除 {contextMenu.keys.length} 条记录</button>
        </div>
      )}
      </div>
    </div>
  );
}

import { ArrowDown, Info } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import type { AnyRow, RulePriorityLayer, RuleWeightOption } from "../../types";
import { BooleanSwitch } from "../controls/BooleanSwitch";
import { NumericInput } from "../controls/NumericInput";
import { paramsFromRow, ruleDisplayLabel, ruleTypeLabel, updateRuleParam } from "../../utils/schedule";
import { rowValue, truthyCell, updateCell } from "../../utils/rows";

type ParamField = {
  key: string;
  label: string;
  suffix: string;
  min: number;
  max?: number;
};

// Rules that expose a business value in the settings workbench.  The backend
// validates the same keys, so the renderer never invents new rule parameters.
const RULE_PARAM_FIELDS: Record<string, ParamField> = {
  H02: { key: "max_days", label: "连续工作最多", suffix: "天", min: 1 },
  H03: { key: "min_hours", label: "班次之间至少", suffix: "小时", min: 1 },
  H04: { key: "rest_days", label: "每 7 天应休", suffix: "天", min: 0, max: 7 },
};

function ruleDescription(row: AnyRow): string {
  const ruleKey = rowValue(row, "rule_key");
  const params = paramsFromRow(row);
  if (ruleKey === "H02" && params.max_days !== undefined) return `连续工作天数不超过 ${params.max_days} 天。`;
  if (ruleKey === "H03" && params.min_hours !== undefined) return `两个班次之间至少间隔 ${params.min_hours} 小时。`;
  if (ruleKey === "H04" && params.rest_days !== undefined) return `每个完整 7 天尽量休足 ${params.rest_days} 天；不足记欠休。`;
  return rowValue(row, "description");
}

function RuleLogicPopover() {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      triggerRef.current?.focus();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  return (
    <div className="rule-logic-help" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)} onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false); }}>
      <button ref={triggerRef} type="button" aria-expanded={open} aria-controls="rule-logic-popover" onFocus={() => setOpen(true)} onClick={() => setOpen(true)}><Info size={16} /><span>系统怎样取舍</span></button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div id="rule-logic-popover" className="rule-logic-popover" role="dialog" aria-label="排班规则取舍说明" initial={{ opacity: 0, y: 6, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 5, scale: 0.98 }} transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}>
            <div><strong>先保护</strong><span>请假、不可排、离职日期、岗位资格、每人每天一班和已确认的人手目标先处理。</span></div>
            <div><strong>再尽量满足</strong><span>休息、团队公平、已采用的员工需求，最后才优化班表体验。</span></div>
            <div><strong>冲突时</strong><span>不同优先层按上下顺序取舍；只有同一层内才比较较高、适中、较低。</span></div>
            <small>按 Esc 关闭</small>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function RuleParamFields({ row, rowIndex, rows, setRows }: { row: AnyRow; rowIndex: number; rows: AnyRow[]; setRows: (rows: AnyRow[]) => void }) {
  const config = RULE_PARAM_FIELDS[rowValue(row, "rule_key")];
  if (!config) return null;
  const params = paramsFromRow(row);
  const current = params[config.key];
  return (
    <label className="rule-field rule-param-field">
      <span>{config.label}</span>
      <div className="inline-input">
        <NumericInput min={config.min} max={config.max} value={current === undefined || current === null ? "" : String(current)} aria-label={config.label} onValueChange={(value) => setRows(updateRuleParam(rows, rowIndex, config.key, Number(value || 0)))} />
        <em>{config.suffix}</em>
      </div>
    </label>
  );
}

function RuleWeightField({ row, rowIndex, rows, setRows, weightOptions }: { row: AnyRow; rowIndex: number; rows: AnyRow[]; setRows: (rows: AnyRow[]) => void; weightOptions: RuleWeightOption[] }) {
  const level = rowValue(row, "weight_level");
  const activeOption = weightOptions.find((option) => option.level === level);
  return (
    <div className="rule-field rule-weight-field">
      <span>同层影响力</span>
      <div className="rule-weight-options" role="group" aria-label="同层影响力">
        {weightOptions.map((option) => (
          <button
            key={option.level}
            type="button"
            className={option.level === level ? "active" : ""}
            aria-pressed={option.level === level}
            title={option.description}
            onClick={() => {
              const nextRows = updateCell(rows, rowIndex, "weight", String(option.weight));
              setRows(updateCell(nextRows, rowIndex, "weight_level", option.level));
            }}
          >
            {option.label}
          </button>
        ))}
      </div>
      <small>{activeOption?.description || "影响力只在本层内比较。"}</small>
    </div>
  );
}

function RuleCard({ row, rowIndex, allRows, setRows, weightOptions }: { row: AnyRow; rowIndex: number; allRows: AnyRow[]; setRows: (rows: AnyRow[]) => void; weightOptions: RuleWeightOption[] }) {
  const ruleKey = rowValue(row, "rule_key");
  const category = rowValue(row, "category");
  const isSoft = category === "soft";
  const canDisable = Boolean(row.can_disable);
  const enabled = truthyCell(rowValue(row, "is_enabled"));
  const hasParams = Boolean(RULE_PARAM_FIELDS[ruleKey]);
  const hasControls = canDisable || hasParams || isSoft;
  return (
    <article className={["rule-card", enabled ? "" : "muted", hasControls ? "has-controls" : ""].filter(Boolean).join(" ")}>
      <div className="rule-card-copy">
        <div className="rule-card-title">
          <strong>{ruleDisplayLabel(ruleKey, rowValue(row, "rule_name"))}</strong>
          {canDisable ? <span className={isSoft ? "rule-kind soft" : "rule-kind hard"}>{ruleTypeLabel(category)}</span> : <span className="rule-kind locked">始终生效</span>}
        </div>
        <p className="rule-card-desc">{ruleDescription(row)}</p>
      </div>
      {hasControls && (
        <div className="rule-card-controls">
          {canDisable && <BooleanSwitch value={rowValue(row, "is_enabled")} labels={{ on: "启用", off: "停用" }} onChange={(nextValue) => setRows(updateCell(allRows, rowIndex, "is_enabled", nextValue))} />}
          {hasParams && <RuleParamFields row={row} rowIndex={rowIndex} rows={allRows} setRows={setRows} />}
          {isSoft && <RuleWeightField row={row} rowIndex={rowIndex} rows={allRows} setRows={setRows} weightOptions={weightOptions} />}
        </div>
      )}
    </article>
  );
}

function RuleRows({ rows, allRows, setRows, weightOptions }: { rows: Array<{ row: AnyRow; rowIndex: number }>; allRows: AnyRow[]; setRows: (rows: AnyRow[]) => void; weightOptions: RuleWeightOption[] }) {
  if (!rows.length) return <div className="quiet-empty compact">本层暂无可编辑规则</div>;
  return (
    <div className="rule-list">
      {rows.map(({ row, rowIndex }) => (
        <RuleCard key={rowValue(row, "rule_key") || rowIndex} row={row} rowIndex={rowIndex} allRows={allRows} setRows={setRows} weightOptions={weightOptions} />
      ))}
    </div>
  );
}

export function RulePriorityWorkbench({ rows, setRows, layers, weightOptions }: { rows: AnyRow[]; setRows: (rows: AnyRow[]) => void; layers: RulePriorityLayer[]; weightOptions: RuleWeightOption[] }) {
  const [openLayers, setOpenLayers] = useState<Set<string>>(() => new Set());
  const toggleLayer = (layerId: string) => setOpenLayers((current) => {
    const next = new Set(current);
    if (next.has(layerId)) next.delete(layerId);
    else next.add(layerId);
    return next;
  });
  const orderedLayers = [...layers].sort((left, right) => left.order - right.order);
  const alwaysOnCount = rows.filter((row) => !Boolean(row.can_disable)).length;
  const adjustableCount = rows.length - alwaysOnCount;
  return (
    <section className="rule-priority-workbench" aria-labelledby="rule-priority-title">
      <div className="rule-priority-heading">
        <div className="rule-priority-heading-copy">
          <h2 id="rule-priority-title">固定优先顺序</h2>
          <p>数字越小越优先；展开可调整规则、影响力和数值。</p>
          <span className="rule-priority-tally">共 {rows.length} 条 · 始终生效 {alwaysOnCount} · 可调 {adjustableCount}</span>
        </div>
        <RuleLogicPopover />
      </div>
      <div className="rule-priority-list">
        {orderedLayers.map((layer, layerIndex) => {
          const layerRows = rows.map((row, rowIndex) => ({ row, rowIndex })).filter(({ row }) => rowValue(row, "layer_id") === layer.layer_id);
          const enabledCount = layerRows.filter(({ row }) => truthyCell(rowValue(row, "is_enabled"))).length;
          const open = openLayers.has(layer.layer_id);
          const contentId = `rule-layer-${layer.layer_id}`;
          const isLast = layerIndex === orderedLayers.length - 1;
          return (
            <section className={["rule-priority-layer", open ? "is-open" : "", isLast ? "is-last" : ""].filter(Boolean).join(" ")} key={layer.layer_id}>
              <button type="button" className="rule-priority-summary" onClick={() => toggleLayer(layer.layer_id)} aria-expanded={open} aria-controls={contentId}>
                <span className="rule-priority-order" aria-hidden="true">{layer.order}</span>
                <span className="rule-priority-copy">
                  <span className="rule-priority-title-row">
                    <strong>{layer.title}</strong>
                    <small className="rule-priority-count">{layerRows.length ? `${enabledCount}/${layerRows.length} 生效` : "暂无规则"}</small>
                  </span>
                  <span className="rule-priority-chips">
                    {layerRows.map(({ row }) => (
                      <span key={rowValue(row, "rule_key")} className={truthyCell(rowValue(row, "is_enabled")) ? "rule-chip" : "rule-chip muted"}>{ruleDisplayLabel(rowValue(row, "rule_key"), rowValue(row, "rule_name"))}</span>
                    ))}
                  </span>
                </span>
                <span className="rule-priority-meta">{open ? "收起" : "展开"}<ArrowDown size={15} /></span>
              </button>
              <AnimatePresence initial={false}>
                {open && (
                  <motion.div id={contentId} className="rule-priority-content" initial={{ height: 0, opacity: 0, y: 4 }} animate={{ height: "auto", opacity: 1, y: 0 }} exit={{ height: 0, opacity: 0, y: -3 }} transition={{ height: { duration: 0.24, ease: [0.16, 1, 0.3, 1] }, opacity: { duration: 0.18, ease: [0.16, 1, 0.3, 1] }, y: { duration: 0.2, ease: [0.16, 1, 0.3, 1] } }}>
                    <div className="rule-priority-explanation">
                      <div><span>保护</span><p>{layer.protects.replace(/Backup\s*支援/g, "跨岗支援")}</p></div>
                      <div><span>取舍</span><p>{layer.tries}</p></div>
                      <div><span>冲突</span><p>{layer.conflict}</p></div>
                    </div>
                    <RuleRows rows={layerRows} allRows={rows} setRows={setRows} weightOptions={weightOptions} />
                  </motion.div>
                )}
              </AnimatePresence>
            </section>
          );
        })}
      </div>
    </section>
  );
}

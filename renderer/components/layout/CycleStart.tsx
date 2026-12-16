import { ArrowRight, Briefcase, CalendarPlus, CaretRight, Users, type Icon } from "@phosphor-icons/react";
import { pageName } from "../../pageRegistry";
import { PageHeader } from "./PageHeader";

type SetupView = "positionCpd" | "employees" | "cycleDemand";
const preparation: Array<{ view: SetupView; icon: Icon; title: string; hint: string }> = [
  { view: "positionCpd", icon: Briefcase, title: "配置岗位与班次", hint: "设置岗位、班次时间和每班人数范围；已有资料可以直接跳过。" },
  { view: "employees", icon: Users, title: "准备人员名册", hint: "新增或导入员工，指定主岗位和可支援的岗位。" },
  { view: "cycleDemand", icon: CalendarPlus, title: "创建周期并准备需求", hint: "选定起止日期，导入客服填写的需求表和流入量预测，再去生成班表。" },
];

export function FirstSchedule({ navigate }: { navigate: (view: SetupView) => void }) {
  return (
    <section className="first-schedule" aria-labelledby="first-schedule-heading">
      <div className="first-schedule-intro">
        <span className="first-schedule-eyebrow">第一次使用</span>
        <h2 id="first-schedule-heading">准备好三件事，排出第一张班表</h2>
        <p>按顺序准备基础资料，再创建周期、导入需求并生成班表。已有岗位和人员时，可以直接从第三步开始。</p>
      </div>
      <ol>
        {preparation.map(({ view, icon: Icon, title, hint }) => (
          <li key={view}>
            <button type="button" data-start={view} onClick={() => navigate(view)}>
              <span className="start-step-number" aria-hidden="true">{preparation.findIndex((item) => item.view === view) + 1}</span>
              <span className="start-glyph"><Icon size={23} weight="duotone" aria-hidden /></span>
              <span><strong>{title}</strong><small>{hint}</small></span>
              <span className="start-link">{pageName(view)}<CaretRight size={15} aria-hidden /></span>
            </button>
          </li>
        ))}
      </ol>
      <p className="first-schedule-footnote">已有 Excel 资料？到「基础配置」导入岗位与班次，到「人员管理」导入员工；需求表在「周期与需求」导入。</p>
    </section>
  );
}

const requirements = {
  schedule: ["生成、调整并确认班表", "选好起止日期后，就能按岗位生成班表、检查结果并确认。"],
  dutyRoster: ["根据人员班表安排值班", "创建周期并生成人员班表后，就能从当期人员中安排值班。"],
  conflicts: ["查找违反排班规则的安排", "创建周期并生成班表后，就能按员工、日期和规则排查问题。"],
  fairness: ["复核工作量与欠休", "创建周期并生成班表后，就能查看晚班和周末分配，核对谁需要补休。"],
  attendance: ["对照已确认班表登记出勤差异", "创建周期并确认人员班表后，就能登记实际出勤与原计划的差异。"],
  exports: ["导出班表、报表与设置备份", "创建周期后就能导出各类文件；设置备份始终可用。"],
};

export function CycleRequired({ page, icon, onStart, canSelect }: {
  page: keyof typeof requirements; icon: Icon; onStart: () => void; canSelect: boolean;
}) {
  const [purpose, hint] = requirements[page];
  return (
    <section className="page">
      <PageHeader icon={icon} page={page} subtitle={purpose} />
      <div className="cycle-required">
        <span className="start-glyph"><CalendarPlus size={26} weight="duotone" aria-hidden /></span>
        <h2>{canSelect ? "请选择排班周期" : "先创建一个排班周期"}</h2>
        <p>{canSelect ? "选定后，班表、值班和检查页面都将使用同一周期。" : hint}</p>
        <button type="button" className="button primary" onClick={onStart}>{canSelect ? "选择已有周期" : "前往周期与需求"}<ArrowRight size={16} aria-hidden /></button>
      </div>
    </section>
  );
}

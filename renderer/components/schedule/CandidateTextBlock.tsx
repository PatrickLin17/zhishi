
import { businessText } from "../../utils/schedule";

export function CandidateTextBlock({ title, items, empty }: { title: string; items: string[]; empty: string }) {
  return (
    <div className="candidate-text-block">
      <span>{title}</span>
      {items.length ? (
        <ul>{items.slice(0, 4).map((item) => <li key={item}>{businessText(item)}</li>)}</ul>
      ) : empty ? <small>{empty}</small> : null}
    </div>
  );
}

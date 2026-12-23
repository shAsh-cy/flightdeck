import "./open-items.css";
import type { ExperimentItem, OpenItems as OpenItemsData, ProgressStatus } from "../../generated/results";
import { CommandLine } from "../../components/CommandLine";
import { Icon, type IconName } from "../../components/Icon";
import { ErrorPanel, LoadingPanel } from "../../components/StatePanel";
import { checkOpenItems } from "../../lib/schemas";
import { useResource } from "../../lib/useResource";

const REGENERATE = "flightdeck report";

const STATUS: Record<ProgressStatus, { word: string; icon: IconName }> = {
  complete: { word: "Complete", icon: "check" },
  partial: { word: "Partly run", icon: "triangle" },
  not_run: { word: "Not run", icon: "clock" },
};

/** One segment per experiment, filled for each complete one. The heading says the same in words. */
function Progress({ complete, total }: { complete: number; total: number }) {
  return (
    <svg className="open-items__bar" viewBox={`0 0 ${String(total * 20)} 8`} preserveAspectRatio="none" aria-hidden="true">
      {Array.from({ length: total }, (_, i) => (
        <rect key={i} className={i < complete ? "open-items__done" : "open-items__open"} x={i * 20 + 1} y={1} width={18} height={6} />
      ))}
    </svg>
  );
}

function Item({ item }: { item: ExperimentItem }) {
  const { word, icon } = STATUS[item.status];
  return (
    <li className={`open-item open-item--${item.status}`}>
      <p className="open-item__status"><Icon name={icon} /> {word}</p>
      <div className="open-item__body">
        <p><span className="mono open-item__id">{item.id}</span> {item.title}</p>
        <p className="open-item__detail">{item.detail}</p>
        <CommandLine command={item.command} label={item.status === "complete" ? "Reproduce" : "Run it"} />
      </div>
    </li>
  );
}

function Checklist({ data }: { data: OpenItemsData }) {
  const { complete, total, items } = data;
  const split = new Set(items.map((i) => i.experiment)).size < items.length;
  return (
    <>
      <Progress complete={complete} total={total} />
      <p className="open-items__note">
        {complete === total ? "Nothing is left to run." : "Each item gives its status and the command that runs it."}
        {split && " An experiment listed in parts counts once, when every part is complete."}
      </p>
      <ul className="open-items__list">
        {items.map((item) => <Item key={item.id} item={item} />)}
      </ul>
    </>
  );
}

/** The pre-registered experiments as a checklist: what is done, what is not, and how to run it. */
export function OpenItems() {
  const [resource, retry] = useResource("data/open-items.json", checkOpenItems);
  if (resource.status === "loading") return <LoadingPanel what="the experiment checklist" />;
  if (resource.status === "error") return <ErrorPanel what="the experiment checklist" error={resource.error} retry={retry} regenerate={REGENERATE} />;
  const { complete, total } = resource.data;
  return (
    <section className="open-items" aria-labelledby="open-items-title">
      <h2 id="open-items-title" className="section__title">{complete} of {total} experiments complete</h2>
      <Checklist data={resource.data} />
    </section>
  );
}

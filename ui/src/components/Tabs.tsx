interface TabItem {
  id: string;
  label: string;
  href: string;
}

interface TabsProps {
  label: string;
  items: readonly TabItem[];
  current: string | null;
  size?: "large" | "small";
}

/** Navigation between hash routes, styled as tabs. Links keep back and forward working. */
export function Tabs({ label, items, current, size = "large" }: TabsProps) {
  return (
    <nav aria-label={label} className={`tabs tabs--${size}`}>
      <ul className="tabs__list">
        {items.map((item) => (
          <li key={item.id}>
            <a className="tabs__tab" href={item.href} aria-current={item.id === current ? "page" : undefined}>
              {item.label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

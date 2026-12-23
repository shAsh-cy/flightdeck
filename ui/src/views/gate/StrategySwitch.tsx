import type { Strategy } from "../../generated/results";
import { strategyName } from "../../lib/format";

interface StrategySwitchProps {
  strategies: readonly Strategy[];
  value: Strategy;
  onChange: (strategy: Strategy) => void;
}

/** Radio buttons, so arrow keys and screen readers work without extra code. */
export function StrategySwitch({ strategies, value, onChange }: StrategySwitchProps) {
  return (
    <fieldset className="switch">
      <legend className="plate">Strategy on the board</legend>
      <div className="switch__options">
        {strategies.map((s) => (
          <label key={s} className="switch__option">
            <input type="radio" name="strategy" value={s} checked={s === value} onChange={() => { onChange(s); }} />
            <span>{strategyName(s)}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

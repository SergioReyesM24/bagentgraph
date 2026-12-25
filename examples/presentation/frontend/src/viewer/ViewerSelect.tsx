import * as Select from "@radix-ui/react-select";
import { useId } from "react";
import "./viewer-select.css";

type Option = {
  value: string;
  label: string;
};

// Radix reserves the empty string for clearing a selection.
const optionPrefix = "option:";
const optionId = (value: string) => `${optionPrefix}${value}`;

export function ViewerSelect({ label, value, options, onChange }: {
  label: string;
  value: string;
  options: readonly Option[];
  onChange: (value: string) => void;
}) {
  const id = useId();
  return <div className="viewer-select">
    <label htmlFor={id}>{label}</label>
    <Select.Root value={optionId(value)} onValueChange={selection => onChange(selection.slice(optionPrefix.length))}>
      <Select.Trigger id={id} className="viewer-select-trigger">
        <Select.Value />
        <Select.Icon asChild><span className="viewer-select-chevron" /></Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Content className="viewer-select-menu" position="popper" align="start" sideOffset={6} collisionPadding={12}>
          <Select.ScrollUpButton className="viewer-select-scroll viewer-select-scroll--up" />
          <Select.Viewport>
            {options.map(option => <Select.Item key={option.value} value={optionId(option.value)}
              className="viewer-select-option">
              <Select.ItemText>{option.label}</Select.ItemText>
              <Select.ItemIndicator className="viewer-select-check" />
            </Select.Item>)}
          </Select.Viewport>
          <Select.ScrollDownButton className="viewer-select-scroll" />
        </Select.Content>
      </Select.Portal>
    </Select.Root>
  </div>;
}

import type { JSX } from "@opentui/solid";
// Small controls shared by the screens.
import { Button, Checkbox, Each, If, Input, Text, View, type ViewRef, windowSize } from "./widgets";
import { signal } from "./reactivity";
import type { Screen } from "./store";

export function ScreenTab(props: {
  tabRef: (node: ViewRef) => void;
  name: "convert" | "queue" | "jobs";
  title: string;
  current: () => Screen;
  onSelect: (s: Screen) => void;
}) {
  const number = { convert: 1, queue: 2, jobs: 3 }[props.name];
  const selected = () => props.current() === props.name;
  const narrow = () => windowSize().width < 100;
  return (
    <Button
      ref={props.tabRef}
      role="tab"
      accessibilityLabel={props.title}
      selected={selected()}
      onPress={() => props.onSelect(props.name)}
      style={{ cursor: "pointer" }}
      class="flex-row px-2 py-1.5 cursor-pointer hover:bg-muted focus:bg-accent selected:bg-pane-selection"
    >
      <Text
        class={selected()
          ? "flex-1 font-semibold underline text-pane-selection-foreground"
          : "flex-1 font-semibold text-foreground"}
      >
        {props.title}
      </Text>
      <If when={!narrow()}>
        <Text class={selected() ? "text-pane-selection-foreground" : "text-muted"}>
          {`[${number}]`}
        </Text>
      </If>
    </Button>
  );
}

export function Hint(props: { label: string; detail: string }) {
  const expanded = signal(false);
  return (
    <View class="gap-1">
      <Button
        accessibilityLabel={`Help for ${props.label}`}
        onPress={() => expanded.set(!expanded())}
        class="self-start px-1"
      >
        <Text class="text-secondary">[!]</Text>
      </Button>
      <If when={expanded()}>
        <Text class="text-primary">{props.detail}</Text>
      </If>
    </View>
  );
}

export function Field(props: {
  label: string;
  value: () => string;
  onChange: (v: string) => void;
  placeholder: string;
  autoFocus?: boolean;
  onSubmit?: () => void;
  disabled?: boolean;
  hint?: string;
}) {
  return (
    <View class="gap-1">
      <View class="flex-row gap-1">
        <Text class="text-muted-foreground">{props.label}</Text>
        <If when={props.hint}>
          <Hint label={props.label} detail={props.hint || ""} />
        </If>
      </View>
      <Input
        ref={node => { if (props.autoFocus) queueMicrotask(() => node.focus()); }}
        onSubmit={props.onSubmit}
        disabled={props.disabled}
        value={props.value()}
        onChange={({ value }) => props.onChange(value)}
        placeholder={props.placeholder}
        accessibilityLabel={props.label}
        class="border border-border focus:border-primary bg-muted rounded-(--radius) px-3 py-2 text-foreground"
      />
    </View>
  );
}

export const paneHint = "Runs the command in a separate terminal pane in this Rex session.";

/** A checkbox with a `[!]` hint beside it. */
export function Option(props: {
  label: string;
  text: string;
  detail: string;
  checked: () => boolean;
  onChange: (v: boolean) => void;
  muted?: boolean;
}) {
  return (
    <View class="flex-row items-center gap-1">
      <Checkbox
        checked={props.checked()}
        onChange={({ checked }) => props.onChange(checked)}
        accessibilityLabel={props.label}
        class="self-start flex-row items-center gap-2 py-1"
      >
        <Text class={props.muted ? "text-muted" : ""}>{props.text}</Text>
      </Checkbox>
      <Hint label={props.label} detail={props.detail} />
    </View>
  );
}

export function Action(props: { title: string; busy: () => boolean; onPress: () => void }) {
  return (
    <Button
      onPress={props.onPress}
      disabled={props.busy()}
      busy={props.busy()}
      class="self-start px-4 py-1 rounded-(--radius) bg-primary disabled:opacity-50"
    >
      <Text class="text-primary-foreground font-semibold">{props.busy() ? "Working…" : props.title}</Text>
    </Button>
  );
}

export function Lines(props: { title: string; lines: () => string[] }) {
  return (
    <If when={props.lines().length > 0}>
      <View class="gap-1 border border-border rounded-(--radius) p-3">
        <Text class="font-semibold text-foreground">{props.title}</Text>
        <Each of={props.lines()} key="index">
          {(line) => <Text class="text-foreground">{line()}</Text>}
        </Each>
      </View>
    </If>
  );
}

/** Keep the prompt visible as a three-row strip in the terminal grid. */
export function Prompt(props: { children: JSX.Element; background?: string }) {
  return <View class={`bg-${props.background ?? "prompt"}`}>
    <Text>{" "}</Text>
    <View class="flex-row items-center">{props.children}</View>
    <Text>{" "}</Text>
  </View>;
}

function conversionStatus(outcome: string) {
  switch (outcome) {
    case "succeeded": return { label: "✓ Succeeded", style: "text-success font-bold" };
    case "failed": return { label: "✗ Failed", style: "text-destructive font-bold" };
    case "cancelled": return { label: "− Cancelled", style: "text-secondary font-bold" };
    default: return { label: outcome, style: "text-foreground" };
  }
}

export function ConversionStatus(props: { outcome: string }) {
  const status = () => conversionStatus(props.outcome);
  return <Text class={status().style}>{status().label}</Text>;
}

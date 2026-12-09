// Small controls shared by the screens.
import { signal, Text, View, windowSize } from "nsh";
import { Button, Checkbox, Input } from "nsh/base";
import type { Screen } from "./store";

export function ScreenTab(props: {
  name: Screen;
  title: string;
  current: () => Screen;
  onSelect: (s: Screen) => void;
}) {
  const number = { convert: 1, queue: 2, jobs: 3, validate: 4, browse: 4 }[props.name];
  const short = { convert: "Imp", queue: "Que", jobs: "Out", validate: "Val", browse: "Val" }[props.name];
  const narrow = () => windowSize().width < 800;
  return (
    <Button
      role="tab"
      accessibilityLabel={props.title}
      selected={props.current() === props.name}
      onPress={() => props.onSelect(props.name)}
      style={{ cursor: "pointer" }}
      class="flex-row px-2 py-1.5 cursor-pointer selected:bg-primary hover:bg-muted focus:bg-accent"
    >
      <Text class="flex-1 text-foreground font-semibold">
        {narrow()
          ? windowSize().width >= 520
            ? props.title
            : short
          : `${props.current() === props.name ? "∙ " : "  "}${props.title}`}
      </Text>
      <If when={!narrow()}>
        <Text class="text-muted">{`[${number}]`}</Text>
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
        <Text class="text-muted-foreground">{props.detail}</Text>
      </If>
    </View>
  );
}

export function Field(props: {
  label: string;
  value: () => string;
  onChange: (v: string) => void;
  placeholder: string;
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

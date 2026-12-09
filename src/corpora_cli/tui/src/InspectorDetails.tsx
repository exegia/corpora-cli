import type { JSX } from "@opentui/solid";
import { recordValue } from "./commands";
import { Each, If, Text, View } from "./widgets";

export function DetailSection(props: { title: string; children: JSX.Element }) {
  return <View>
    <Text class="font-bold text-secondary">{props.title}</Text>
    {props.children}
  </View>;
}

export function ValidationDetails(props: { result: Record<string, unknown> }) {
  const reasons = () => Array.isArray(props.result.reasons) ? props.result.reasons.map(String) : [];
  const checks = () => {
    const record = props.result.checks;
    return record && typeof record === "object" ? Object.entries(record) : [];
  };
  return <>
    <If when={reasons().length}>
      <DetailSection title="Findings">
        <Each of={reasons()} key="index">
          {reason => <Text class="text-destructive">{reason()}</Text>}
        </Each>
      </DetailSection>
    </If>
    <If when={checks().length}>
      <DetailSection title="Checks">
        <Each of={checks()} key={entry => entry[0]}>
          {entry => {
            const value = () => entry()[1];
            const style = () => value() === true ? "text-success" : value() === false ? "text-destructive" : "text-muted-foreground";
            return <Text class={style()}>{`${entry()[0]}: ${recordValue(value())}`}</Text>;
          }}
        </Each>
      </DetailSection>
    </If>
  </>;
}

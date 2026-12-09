// Details of the current selection, beside or below the workspace.
import { Each, If, Scroll, Text, View, windowSize } from "./widgets";
import { resolvePath } from "./commands";
import { formatSize } from "./environment";
import { DetailSection, ValidationDetails } from "./InspectorDetails";
import { compact, railWidth } from "./layout";
import type { Store } from "./store";

function InspectorBody({ app }: { app: Store }) {
  const { screen, source, failure, running } = app;
  return <box paddingX={1} paddingY={1} rowGap={1} flexShrink={0}>
    <DetailSection title={screen() === "convert" ? "Selected source" : screen() === "queue" ? "Active target" : "Dataset"}>
      <Text class="text-foreground">{screen() === "convert" ? source() || "Select a source file."
        : screen() === "queue" ? app.runTarget() || "—"
        : screen() === "jobs" ? app.selectedResult()?.path || "—" : app.corpus() || "—"}</Text>
      <If when={screen() === "convert" && source()}>
        <Text class="text-muted-foreground">{resolvePath(source(), app.env)}</Text>
      </If>
    </DetailSection>
    <If when={screen() === "convert" && source()}>
      <DetailSection title="Metadata">
        <Text>{`Format   ${source().split(".").pop()?.toUpperCase() || "—"}`}</Text>
        <If when={app.selectedFile()}>{file => <Text>{`Size     ${formatSize(file().size)}`}</Text>}</If>
        <Text>Target   Text-Fabric (.tf)</Text>
      </DetailSection>
      <DetailSection title="Destination"><Text>{app.destination()}</Text></DetailSection>
    </If>
    <If when={screen() === "queue" && app.attempt()}>
      <DetailSection title={failure() ? "Recovery" : "Current stage"}>
        <Text class={failure() ? "text-destructive" : "text-foreground"}>{failure() || app.phase() || (running() ? "Starting" : "Finished")}</Text>
        <If when={failure()}><Text class="text-muted-foreground">Retry reuses the source, output and job settings.</Text></If>
      </DetailSection>
    </If>
    <If when={screen() === "browse" && app.node().length}>
      <DetailSection title="TF features">
        <Each of={app.node()} key="index">{line => <Text>{line()}</Text>}</Each>
      </DetailSection>
    </If>
    <If when={screen() === "validate" ? app.verdict() : null}>{v => <ValidationDetails result={v()} />}</If>
  </box>;
}

export function Inspector({ app }: { app: Store }) {
  const title = () => ({ convert: "File", queue: app.failure() ? "Recovery" : "Job",
    jobs: "Output", validate: "Validation", browse: "Node" })[app.screen()];
  const status = () => app.screen() === "queue" ? app.failure() ? "Failed" : app.running() ? "Running" : ""
    : app.screen() === "convert" && app.source() ? "Selected" : "";
  return <View class="border border-border focus-within:border-primary"
    style={{ width: compact() ? "100%" : Math.max(27, Math.floor((windowSize().width - railWidth() - 3) * 0.40)) }}>
    <View class="border-b border-border px-1 flex-row gap-1">
      <Text class="flex-1 font-bold text-foreground">{`${title()} inspector`}</Text>
      <If when={status()}><Text class={app.failure() && app.screen() === "queue" ? "text-destructive" : "text-secondary"}>{status()}</Text></If>
    </View>
    <If when={compact()} else={<Scroll><InspectorBody app={app} /></Scroll>}>
      <InspectorBody app={app} />
    </If>
  </View>;
}

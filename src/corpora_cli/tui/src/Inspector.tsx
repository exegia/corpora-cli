// The inspector beside the main panel: details of what the screen has selected.
import { If, Text, View, windowSize } from "./widgets";
import { recordLines, resolvePath } from "./commands";
import { Lines } from "./components";
import { formatSize } from "./environment";
import { compact, railWidth } from "./layout";
import type { Store } from "./store";

export function Inspector(props: { app: Store }) {
  const app = props.app;
  const { screen, source, failure, running } = app;
  return (
    <View class="border border-border focus-within:border-primary bg-muted" style={{width: compact() ? "100%" : Math.max(27, Math.floor((windowSize().width - railWidth() - 3) * 0.40))}}>
      <View class="border-b border-border px-2 py-1 flex-row items-center">
        <Text class="flex-1 font-bold text-foreground">{`INSPECTOR • ${({convert:"FILE",queue:failure() ? "RECOVERY" : "JOB",jobs:"OUTPUT",validate:"VALIDATION",browse:"NODE"})[screen()]}`}</Text>
        <Text class="text-secondary">{screen() === "queue" ? failure() ? "[FAILED]" : running() ? "[RUNNING]" : "" : screen() === "convert" && source() ? "[SELECTED]" : ""}</Text>
      </View>
      <View class="p-3 gap-2">
        <Text class="text-muted-foreground">{screen() === "convert" ? "SELECTED SOURCE" : screen() === "queue" ? "ACTIVE TARGET" : "DATASET"}</Text>
        <Text class="text-foreground">{screen() === "convert" ? source() || "Select a source file." : screen() === "queue" ? app.runTarget() || "—" : screen() === "jobs" ? app.selectedResult()?.path || "—" : app.corpus() || "—"}</Text>
        <If when={screen() === "convert" && source()}>
          <Text class="text-muted-foreground">{resolvePath(source(), app.env)}</Text>
          <Text class="border-t border-border pt-2 text-muted-foreground">METADATA</Text>
          <Text class="text-foreground">{`Format:    ${source().split(".").pop()?.toUpperCase() || "—"}`}</Text>
          <If when={app.selectedFile()}>{(file) => <Text class="text-foreground">{`Size:      ${formatSize(file().size)}`}</Text>}</If>
          <Text class="text-foreground">Target:    Text-Fabric (.tf)</Text>
          <Text class="text-muted-foreground">DESTINATION</Text><Text class="text-foreground">{app.destination()}</Text>
        </If>
        <If when={screen() === "queue" && app.attempt()}>
          <Text class="text-muted-foreground">{failure() ? "RECOVERY" : "CURRENT STAGE"}</Text>
          <Text class="text-foreground">{failure() || app.phase() || (running() ? "Starting" : "Finished")}</Text>
          <If when={failure()}><Text class="text-muted-foreground">Retry reuses the source, output and job settings.</Text></If>
        </If>
        <If when={screen() === "browse" && app.node().length}><Lines title="TF FEATURES" lines={app.node} /></If>
        <If when={screen() === "validate" && app.verdict()}><Lines title="DIAGNOSTICS" lines={() => (app.verdict()?.reasons as string[]) || []} /></If>
        <If when={screen() === "jobs" ? app.selectedResult() : undefined}>{(row) => <View class="gap-1">
          <Text class="font-bold">{`Conversion: ${row().outcome}`}</Text>
          <Text>{`${row().remote ? "Reopened" : "Finished"}: ${row().time}`}</Text>
          <If when={row().source}><Text>{row().source}</Text></If>
          <If when={row().job}><Text>{`Job: ${row().job}`}</Text></If>
          <If when={row().outcome !== "succeeded"}><Text class="text-destructive">{`${row().stage || "Conversion"}: ${row().reason || "No failure reason recorded."}`}</Text></If>
          <If when={row().remote && row().outcome !== "succeeded"}><Text>Retry requires the original local inputs.</Text></If>
          <If when={row().receipt}><Lines title="Saved job" lines={() => recordLines(row().receipt)} /></If>
          <If when={row().validation}>{(v) => <View>
            <Text>{`Validation: ${v().error || (v().valid ? "valid" : "invalid")}`}</Text>
            <Lines title="Reasons" lines={() => (v().reasons as string[]) || []} />
            <Lines title="Checks" lines={() => recordLines(v().checks)} />
          </View>}</If>
        </View>}</If>
      </View>
    </View>
  );
}

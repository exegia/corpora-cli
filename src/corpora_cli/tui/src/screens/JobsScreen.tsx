// Completed: local results, and saved jobs reopened by ID.
import { Button, If, Input, Text, View } from "../widgets";
import { ConversionStatus, Field, Lines, Prompt } from "../components";
import { ValidationDetails } from "../InspectorDetails";
import { recordLines } from "../commands";
import type { Store } from "../store";

export function JobsScreen(props: { app: Store }) {
  const app = props.app;
  return (
    <View>
      <If when={app.historyWarning()}><Text class="text-destructive">{app.historyWarning()}</Text></If>
      <If when={!app.results().length}><Text class="text-muted-foreground">No completed conversions yet.</Text></If>
      <If when={app.selectedResult()}>{(row) => <View class="gap-1">
        <View class="flex-row items-center gap-2">
          <ConversionStatus outcome={row().outcome} />
          <If when={row().outcome === "succeeded"}>
            <Button accessibilityLabel="Validate dataset" disabled={app.busy()} onPress={() => app.openResult("validate")}
              class="bg-muted px-1"><Text class="text-primary font-bold">[ Validate dataset ]</Text></Button>
          </If>
        </View>
        <If when={row().path}><Text>{`Dataset: ${row().path}`}</Text></If>
        <Text>{`${row().remote ? "Reopened" : "Finished"}: ${row().time}`}</Text>
        <If when={row().source}><Text>{row().source}</Text></If>
        <If when={row().job}><Text>{`Job: ${row().job}`}</Text></If>
        <If when={row().outcome !== "succeeded"}><Text class="text-destructive">{`${row().stage || "Conversion"}: ${row().reason || "No failure reason recorded."}`}</Text></If>
        <If when={row().remote && row().outcome !== "succeeded"}><Text>Retry requires the original local inputs.</Text></If>
        <If when={row().receipt}><Lines title="Saved job" lines={() => recordLines(row().receipt)} /></If>
        <If when={row().validation}>{(v) => <View class="gap-4">
          <Text class={v().valid === true && !v().error ? "font-bold text-success" : "font-bold text-destructive"}>{`Validation: ${v().error || (v().valid ? "valid" : "invalid")}`}</Text>
          <ValidationDetails result={v()} />
        </View>}</If>
      </View>}</If>
      <If when={app.lookupId().trim()}>
        <Field label="Save ZIP as" hint="The local file where the downloaded bundle will be written." value={app.archive} onChange={app.archive.set} placeholder="edition.zip" />
      </If>
    </View>
  );
}

function JobAction(props: { title: string; busy: () => boolean; onPress: () => void }) {
  return <Button accessibilityLabel={props.title} disabled={props.busy()} onPress={props.onPress}
    class="border border-border focus:border-primary bg-muted px-1">
    <Text class={props.busy() ? "text-muted" : "text-foreground font-bold"}>{props.title}</Text>
  </Button>;
}

export function JobActions(props: { app: Store }) {
  const app = props.app;
  return <View class="flex-row flex-wrap px-1 gap-1">
    <If when={app.selectedResult()?.outcome === "succeeded"}>
      <JobAction title="Open dataset" busy={app.busy} onPress={() => app.openResult("browse")} />
    </If>
    <If when={app.selectedResult()?.request && app.selectedResult()?.outcome !== "succeeded"}>
      <JobAction title="Retry" busy={app.busy} onPress={app.retryResult} />
    </If>
    <JobAction title="Validate by path" busy={app.busy} onPress={app.otherCorpus} />
    <If when={app.lookupId().trim()}>
      <JobAction title="Download bundle" busy={app.busy} onPress={app.downloadJob} />
    </If>
  </View>;
}

export function SavedJobPrompt(props: { app: Store }) {
  const app = props.app;
  return <View class="px-3">
    <Text class="text-muted-foreground">Saved job ID · Enter to look up</Text>
    <Prompt>
      <Input accessibilityLabel="Saved job ID" value={app.lookupId()}
        placeholder="  Paste a saved job ID…" onChange={({ value }) => app.lookupId.set(value)}
        onSubmit={app.checkJob} class="flex-1 bg-transparent text-foreground" />
    </Prompt>
  </View>;
}

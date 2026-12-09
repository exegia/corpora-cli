// Completed: local results, and saved jobs reopened by ID.
import { If, Input, Text, View } from "../widgets";
import { Action, Field, Prompt } from "../components";
import { compact } from "../layout";
import type { Store } from "../store";

export function JobsScreen(props: { app: Store }) {
  const app = props.app;
  const { lookupId, results } = app;
  return (
    <View class={compact() ? "gap-4" : "gap-5"}>
      <If when={app.historyWarning()}><Text class="text-destructive">{app.historyWarning()}</Text></If>
      <If when={!results().length}><Text class="text-muted-foreground">No completed attempts yet.</Text></If>
      <If when={app.selectedResult()?.outcome === "succeeded"}>
        <Action title="Open dataset" busy={app.busy} onPress={() => app.openResult("browse")} />
        <Action title="Validate" busy={app.busy} onPress={() => app.openResult("validate")} />
      </If>
      <If when={app.selectedResult()?.request && app.selectedResult()?.outcome !== "succeeded"}>
        <Action title="Retry" busy={app.busy} onPress={app.retryResult} />
      </If>
      <Action title="Validate by path" busy={app.busy} onPress={app.otherCorpus} />
      <If when={lookupId().trim()}>
        <Field label="Save ZIP as" hint="The local file where the downloaded bundle will be written." value={app.archive} onChange={app.archive.set} placeholder="edition.zip" />
        <Action title="Download bundle" busy={app.busy} onPress={app.downloadJob} />
      </If>
    </View>
  );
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

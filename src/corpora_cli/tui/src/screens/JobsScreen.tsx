// Completed: local results, and saved jobs reopened by ID.
import { Text, View } from "nsh";
import { Button } from "nsh/base";
import { Action, Field } from "../components";
import { compact } from "../layout";
import type { Store } from "../store";

export function JobsScreen(props: { app: Store }) {
  const app = props.app;
  const { corpus, lookupId, results } = app;
  return (
    <View class={compact() ? "gap-4" : "gap-5"}>
      <If when={!results().length}><Text class="text-muted-foreground">No local results yet. Reopen a saved job by ID below.</Text></If>
      <View class="flex-row bg-muted px-1"><Text class="flex-1 text-muted-foreground">DATASET</Text><Text class="text-muted-foreground">STATUS</Text></View>
      <Each of={results()} key={(row) => row.path}>
        {(row) => <Button onPress={() => { corpus.set(row().path); lookupId.set(row().job); }} class="flex-row hover:bg-muted focus:bg-accent" classList={{"bg-primary":corpus() === row().path}}>
          <Text class="flex-1 text-foreground">{`${corpus() === row().path ? ">" : " "} ${row().path.split("/").pop()}`}</Text><Text class="text-foreground">[✓] DONE</Text>
        </Button>}
      </Each>
      <If when={results().length > 0}>
        <Action title="Inspect dataset" busy={app.busy} onPress={() => app.navigate("validate")} />
      </If>
      <Field label="Saved job ID" hint="The ID from a conversion saved with your Corpora account." value={lookupId} onChange={lookupId.set} placeholder="Paste the ID from a saved EPUB conversion" />
      <Action title="Check progress" busy={app.busy} onPress={app.checkJob} />
      <If when={lookupId().trim()}>
        <Field label="Save ZIP as" hint="The local file where the downloaded bundle will be written." value={app.archive} onChange={app.archive.set} placeholder="edition.zip" />
        <Action title="Download bundle" busy={app.busy} onPress={app.downloadJob} />
      </If>
    </View>
  );
}

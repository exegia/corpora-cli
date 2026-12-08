// Validation: check a corpus and show its verdict.
import { Text, View } from "nsh";
import { Button } from "nsh/base";
import { recordLines } from "../commands";
import { Action, Field, Lines } from "../components";
import { compact } from "../layout";
import type { Store } from "../store";

export function ValidateScreen(props: { app: Store }) {
  const app = props.app;
  return (
    <View class={compact() ? "gap-4" : "gap-5"}>
      <Button onPress={() => app.navigate("jobs")}><Text>← Completed</Text></Button>
      <Button onPress={() => app.navigate("browse")}><Text class="text-foreground">Browse sections →</Text></Button>
      <If when={!app.scoped()} else={<Text>{app.corpus()}</Text>}>
      <Field label="Corpus" hint="The local Text-Fabric dataset or archive to inspect." value={app.corpus} onChange={app.setCorpus} disabled={app.busy()} placeholder="a bundle directory, or a .zip / .corpus archive" />
      </If>
      <Action title="Check corpus" busy={app.busy} onPress={app.validate} />
      <If when={app.verdict()}>
        {(result) => (
          <View class="gap-2">
            <If when={result().valid === true}><Text class="font-bold text-foreground">[✓] Corpus is valid</Text></If>
            <If when={result().valid !== true}><Text class="bg-destructive text-background font-bold">[!] Corpus validation failed</Text></If>
            <Lines title="Reasons" lines={() => ((result().reasons ?? []) as unknown[]).map(String)} />
            <Lines title="Checks" lines={() => recordLines(result().checks)} />
            <Lines title="Stats" lines={() => recordLines(result().stats)} />
          </View>
        )}
      </If>
    </View>
  );
}

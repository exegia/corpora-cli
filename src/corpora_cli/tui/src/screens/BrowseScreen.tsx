// Browse: a corpus's sections, the passages under one, and a node's features.
import { Text, View } from "nsh";
import { Button } from "nsh/base";
import { Action, Field, Lines } from "../components";
import { compact } from "../layout";
import type { Store } from "../store";

export function BrowseScreen(props: { app: Store }) {
  const app = props.app;
  return (
    <View class={compact() ? "gap-4" : "gap-5"}>
      <Button onPress={() => app.navigate(app.scoped() ? "jobs" : "validate")}><Text class="text-foreground">{app.scoped() ? "← Completed" : "← Validation checks"}</Text></Button>
      <If when={!app.scoped()} else={<Text>{app.corpus()}</Text>}>
      <Field label="Corpus" hint="The local Text-Fabric dataset or archive to inspect." value={app.corpus} onChange={app.setCorpus} disabled={app.busy()} placeholder="a bundle directory, or a .zip / .corpus archive" />
      </If>
      <Action title="Load sections" busy={app.busy} onPress={app.browse} />
      <If when={app.passages().length > 0}>
        <View class="gap-1 border border-border rounded-(--radius) p-3">
          <Text class="font-semibold text-foreground">{`Passages: ${app.passagesOf()}`}</Text>
          <Each of={app.passages()} key={(row) => row.node}>
            {(row) => (
              <Button onPress={() => app.inspect(row().node)} class="hover:bg-muted" accessibilityLabel={`Inspect node ${row().node}`}>
                <Text class="text-foreground line-clamp-3">{`${row().ref}  ${row().text}`}</Text>
              </Button>
            )}
          </Each>
        </View>
      </If>
      <If when={app.node().length}><Text class="text-muted-foreground">Selected node features are in the inspector.</Text></If>
      <Lines title="Node types" lines={app.nodeTypes} />
    </View>
  );
}

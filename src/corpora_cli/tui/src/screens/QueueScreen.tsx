// Queue: the running conversion, its stages and its log; retry after a failure.
import { Text, View } from "nsh";
import { Button } from "nsh/base";
import { Action, Lines } from "../components";
import type { Store } from "../store";

export function QueueScreen(props: { app: Store }) {
  const app = props.app;
  const { failure, phase, running, stages, stageNumber } = app;
  return (
    <View class="gap-2">
      <If when={failure()}>
        <View class="border border-destructive px-2 py-1">
          <Text class="bg-destructive text-background font-bold">
            {phase() === "validating" ? "[!] EPUB validation failed" : "[!] Conversion stopped"}
          </Text>
          <Text class="text-foreground">{failure()}</Text>
        </View>
      </If>
      <If when={app.batchCount() > 1}>
        <Text class="font-bold text-foreground">{`OVERALL BATCH · file ${app.batchCount() - app.pending().length} of ${app.batchCount()}`}</Text>
      </If>
      <Text class="text-muted-foreground">{app.attempt() || "No conversions in this session."}</Text>
      <Each of={app.pending()} key={(req) => req.source}>
        {(req) => <Text class="text-muted-foreground">{`[ ] ${req().source} · queued`}</Text>}
      </Each>
      <If when={app.attempt()}>
        <Text class="text-secondary">
          {failure() ? "[!] Failed" : running() ? `[▶] ${phase() || "Starting"}` : "[✓] Finished"}
        </Text>
        <If when={stageNumber() > 0}>
          <Text class="text-secondary">{`[${"█".repeat(stageNumber() * 3)}${"░".repeat((stages().length - stageNumber()) * 3)}]  Stage ${stageNumber()}/${stages().length} · ${phase()}`}</Text>
          <View class="flex-row flex-wrap gap-2">
            <Each of={stages()} key={(item) => item}>
              {(item) => (
                <Text class="text-muted-foreground">{`${item() === phase() && failure() ? "[!]" : item() === phase() && running() ? "[▶]" : app.log().includes(item()) ? "[✓]" : "[ ]"} ${item()}`}</Text>
              )}
            </Each>
          </View>
        </If>
        <If when={failure()}>
          <Action title="Retry conversion" busy={app.busy} onPress={app.retry} />
        </If>
        <Button onPress={() => app.showLog.set(!app.showLog())}>
          <Text class="text-foreground">{app.showLog() ? "[l] Hide activity" : "[l] Show activity"}</Text>
        </Button>
        <If when={app.showLog()}>
          <Lines title="ACTIVITY LOG" lines={app.log} />
        </If>
      </If>
    </View>
  );
}

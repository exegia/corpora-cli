// The framed main panel: the current screen under its heading.
import { Scroll, Text, View } from "nsh";
import { Option, paneHint } from "./components";
import { Inspector } from "./Inspector";
import { compact } from "./layout";
import { BrowseScreen } from "./screens/BrowseScreen";
import { ConvertBar, ConvertScreen, PathPrompt } from "./screens/ConvertScreen";
import { JobsScreen } from "./screens/JobsScreen";
import { QueueScreen } from "./screens/QueueScreen";
import { ValidateScreen } from "./screens/ValidateScreen";
import type { Store } from "./store";

export function MainPanel(props: { app: Store }) {
  const app = props.app;
  const { screen, failure, paths } = app;
  const halted = () => screen() === "queue" && Boolean(failure());
  return (
    <View
      class="flex-1 border"
      classList={{ "border-destructive": halted(), "hover:border-primary focus:border-primary": !halted() }}
    >
      <View class="flex-row items-center px-2 py-1 gap-2 bg-muted border-b border-border">
        <If when={screen() !== "convert"}>
          <Text class={halted() ? "bg-destructive text-background" : "bg-primary text-primary-foreground"}>
            {halted() ? "ERR" : ""}
          </Text>
        </If>
        <If when={screen() === "convert"} else={<Text class="flex-1 font-bold text-foreground">{app.heading()}</Text>}>
          <Text class="flex-1 font-bold text-foreground">
            {paths.pickerOpen() ? "File browser" : "Source file or folder"}
          </Text>
        </If>
        <If when={screen() === "jobs"}>
          <Text class="text-secondary">{`${app.results().length} READY`}</Text>
        </If>
      </View>
      <Scroll class="flex-1">
        <View class="px-2 py-2 gap-2">
          <If when={app.env.inRex && screen() === "validate"}>
            <Option
              label="Run in a Rex pane"
              text="Run in a Rex pane"
              detail={paneHint}
              muted
              checked={app.usePane}
              onChange={app.usePane.set}
            />
          </If>
          <If when={screen() === "convert"}>
            <ConvertScreen app={app} />
          </If>
          <If when={screen() === "queue"}>
            <QueueScreen app={app} />
          </If>
          <If when={screen() === "jobs"}>
            <JobsScreen app={app} />
          </If>
          <If when={screen() === "validate"}>
            <ValidateScreen app={app} />
          </If>
          <If when={screen() === "browse"}>
            <BrowseScreen app={app} />
          </If>
        </View>
      </Scroll>
      <If when={screen() === "convert" && !paths.pickerOpen()}>
        <PathPrompt app={app} />
      </If>
      <If when={screen() === "convert" && !paths.pickerOpen() && app.source().trim()}>
        <ConvertBar app={app} />
      </If>
      <If when={compact() && screen() !== "convert"}>
        <Inspector app={app} />
      </If>
    </View>
  );
}

// Import: pick sources, set conversion options, and start converting.
import { Button, Each, If, Input, Text, View } from "../widgets";
import { defaultOutput, resolvePath } from "../commands";
import { Field, Option, paneHint, Prompt } from "../components";
import { colorScheme } from "../reactivity";
import { compact } from "../layout";
import type { Store } from "../store";
import { PathPicker } from "./PathPicker";

export function ConvertScreen(props: { app: Store }) {
  const app = props.app;
  const { env, paths, source } = app;
  return (
    <View class={compact() ? "gap-4" : "gap-5"}>
      <If when={paths.pickerOpen()}>
        <PathPicker paths={paths} />
      </If>
      <If when={!paths.pickerOpen() && source().trim()}>
        <Button
          accessibilityLabel="Conversion options"
          onPress={() => app.optionsOpen.set(!app.optionsOpen())}
          class="self-start"
        >
          <Text class="text-muted">{app.optionsOpen() ? "▾ Conversion options" : "▸ Conversion options"}</Text>
        </Button>
      </If>
      <If when={!paths.pickerOpen() && source().trim() && app.optionsOpen()}>
        <View class="border-l border-border pl-3 gap-2">
          <If when={env.inRex && !app.isEpub()}>
            <Option
              label="Run in a Rex pane"
              text="Run in a Rex pane"
              detail={paneHint}
              checked={app.usePane}
              onChange={app.usePane.set}
            />
          </If>
          <Field
            label={app.selected().length > 1 ? "Batch output parent folder" : "Output folder"}
            value={app.output}
            onChange={app.output.set}
            placeholder={source().trim() ? defaultOutput(resolvePath(source(), env)) : "Beside the source file"}
          />
          <If when={app.isEpub()}>
            <Option
              label="Repair EPUB"
              text="Repair EPUB validation errors"
              checked={app.repair}
              onChange={app.repair.set}
              detail="Tries supported XHTML and duplicate-ID repairs on a copy, then validates it again."
            />
            <If when={app.saveJob()}>
              <Field
                label="Job ID"
                hint="Leave blank for a new conversion. Use the same ID to retry a saved job."
                value={app.jobId}
                onChange={app.jobId.set}
                placeholder="Leave blank for a new job, or enter an ID to retry"
              />
            </If>
          </If>
        </View>
      </If>
      <If when={!paths.pickerOpen() && app.optionsOpen() && app.isEpub()}>
        <Option
          label="Save to my account"
          text="Save progress and ZIP to my Corpora account"
          checked={app.saveJob}
          onChange={app.saveJob.set}
          detail="Uses the Supabase user access token in CORPORA_USER_TOKEN. The account that issued that token can retrieve the job progress and full ZIP from the configured Corpora API."
        />
        <If when={app.saveJob() && app.jobId()}>
          <Text class="text-muted-foreground">{`Job ID  ${app.jobId()}`}</Text>
        </If>
      </If>
    </View>
  );
}

/** The path prompt pinned under Import, with Tab completion above it. */
export function PathPrompt(props: { app: Store }) {
  const { paths } = props.app;
  const { suggestions, highlighted } = paths;
  const background = () => colorScheme() === "light" ? "import-prompt" : "prompt";
  return (
    <View class="px-3">
      <If when={suggestions().length > 0}>
        <View>
          <Each
            of={suggestions().slice(Math.floor(highlighted() / 5) * 5, Math.floor(highlighted() / 5) * 5 + 5)}
            key={(entry) => entry.name}
          >
            {(entry) => (
              <Text class={suggestions()[highlighted()]?.name === entry().name ? "bg-completion text-completion-foreground px-2" : "px-2"}>
                {`${suggestions()[highlighted()]?.name === entry().name ? "› " : "  "}${entry().name}${entry().folder ? "/" : ""}`}
              </Text>
            )}
          </Each>
        </View>
      </If>
      <Prompt background={background()}>
        <Input
          background={background()}
          accessibilityLabel="Source file or folder"
          value={paths.draft()}
          placeholder="  Type a file or folder path…"
          onChange={({ value }) => paths.editPath(value)}
          onBlur={paths.leavePath}
          onEditKey={paths.handleCompletionKey}
          class="flex-1 text-foreground bg-transparent"
        />
      </Prompt>
      <If
        when={suggestions().length > 0}
        else={
          <Button accessibilityLabel="Open path" onPress={paths.togglePath} class="self-start px-1">
            <Text class="text-muted">Browse files… [o]</Text>
          </Button>
        }
      >
        <Text class="text-muted-foreground">↑↓ Select Tab Complete Esc Dismiss</Text>
      </If>
    </View>
  );
}

/** Where the conversion lands, and the button that starts it. */
export function ConvertBar(props: { app: Store }) {
  const app = props.app;
  return (
    <View class="border-t border-border px-2 py-1 gap-2 flex-row items-center flex-wrap">
      <Text class="flex-1 text-muted-foreground">{`Save to ${app.destination()}`}</Text>
      <Button
        accessibilityLabel="Start conversion"
        disabled={app.busy()}
        onPress={app.convert}
        class="bg-primary px-2 py-1"
      >
        <Text class="text-primary-foreground">
          {`[c] Convert ${app.selected().length} selected`}
        </Text>
      </Button>
    </View>
  );
}

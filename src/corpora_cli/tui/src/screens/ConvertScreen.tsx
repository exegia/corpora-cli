// Import: pick sources, set conversion options, and start converting.
import { Text, View } from "nsh";
import { Button, Input } from "nsh/base";
import { defaultOutput, resolvePath } from "../commands";
import { Field, Option, paneHint } from "../components";
import { formatSize } from "../environment";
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
      <If when={!paths.pickerOpen() && env.files.length > 0}>
        <View class="gap-1">
          <View class="flex-row items-center gap-2">
            <Text class="flex-1 text-muted-foreground">In this folder</Text>
            <Button accessibilityLabel="Filter files" onPress={() => app.filterOpen.set(!app.filterOpen())}>
              <Text>Filter [/]</Text>
            </Button>
          </View>
          <If when={app.filterOpen()}>
            <Field label="Filename filter" value={app.filter} onChange={app.filter.set} placeholder="Filter files" />
          </If>
          <Each
            of={env.files.filter((file) => file.name.toLowerCase().includes(app.filter().toLowerCase()))}
            key={(file) => file.name}
          >
            {(file) => (
              <Button
                onPress={() => app.toggleFile(file().name)}
                accessibilityLabel={file().name}
                class="flex-row px-1 hover:bg-muted focus:bg-accent"
                classList={{ "bg-primary": source() === file().name }}
              >
                <Text class="flex-1 text-foreground">{`${source() === file().name ? ">[x]" : app.selected().includes(file().name) ? " [x]" : " [ ]"}  ${file().name}`}</Text>
                <If when={!compact()}>
                  <Text class="text-muted">{`${(file().name.split(".").pop() || "").toUpperCase().padEnd(5)} ${formatSize(file().size).padStart(8)}`}</Text>
                </If>
              </Button>
            )}
          </Each>
        </View>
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
  const { paths, source } = props.app;
  const { suggestions, highlighted } = paths;
  return (
    <View class="px-3">
      <If when={suggestions().length > 0}>
        <View>
          <Each
            of={suggestions().slice(Math.floor(highlighted() / 5) * 5, Math.floor(highlighted() / 5) * 5 + 5)}
            key={(entry) => entry.name}
          >
            {(entry) => (
              <Text class={suggestions()[highlighted()]?.name === entry().name ? "bg-completion px-2" : "px-2"}>
                {`${suggestions()[highlighted()]?.name === entry().name ? "› " : "  "}${entry().name}${entry().folder ? "/" : ""}`}
              </Text>
            )}
          </Each>
        </View>
      </If>
      <Text class="bg-prompt"></Text>
      <View class=" flex-row items-center gap-2">
        <Input
          accessibilityLabel="Source file or folder"
          value={source()}
          placeholder="  Type a file or folder path…"
          onChange={({ value }) => paths.editPath(value)}
          onBlur={paths.leavePath}
          class="flex-1 text-foreground bg-transparent"
        />
      </View>
      <Text class="bg-prompt"></Text>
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
          {app.source() ? `[c] Convert ${app.selected().length || 1} selected` : "[c] Convert → TF"}
        </Text>
      </Button>
    </View>
  );
}

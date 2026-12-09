// The folder browser opened from Import with `o`.
import { Button, Each, If, Text, View } from "../widgets";
import { Field } from "../components";
import { pageSize, type Paths } from "../paths";

export function PathPicker(props: { paths: Paths; corpus?: boolean }) {
  const p = props.paths;
  return <View class="border border-border px-3 py-2 gap-2 bg-browser">
    <Button accessibilityLabel="Close browser" class="self-start" onPress={() => p.pickerOpen.set(false)}><Text class="text-muted-foreground">{props.corpus ? "Close picker" : "← Back to import"}</Text></Button>
    <Text class="text-muted-foreground">{p.directory()}</Text>
    <If when={p.pickerMessage()}><Text class="text-destructive">{p.pickerMessage()}</Text></If>
    <If when={p.loadingFolder()}><Text>Opening folder…</Text></If>
    <If when={p.directory() && !p.loadingFolder()}>
      <View class="flex-row flex-wrap gap-4">
        <Button disabled={p.directory() === p.parentDirectory()} onPress={() => p.visitFolder(p.parentDirectory())}><Text>↑ Parent folder</Text></Button>
        <Button onPress={() => p.choosePath(p.directory())}><Text>Use this folder</Text></Button>
      </View>
      <Field label="Filter this folder" value={p.prefix} onChange={v => { p.prefix.set(v); p.page.set(0); }} placeholder="Part of a file or folder name" />
      <Each of={p.matches().slice(p.page() * pageSize, (p.page() + 1) * pageSize)} key={entry => entry.name}>
        {entry => <Button class="self-start px-1" onPress={() => {
          const path = p.directory().replace(/\/+$/, "") + "/" + entry().name;
          if (entry().folder) p.visitFolder(path); else p.choosePath(path);
        }}><Text>{entry().folder ? entry().name + "/" : entry().name}</Text></Button>}
      </Each>
      <If when={!p.matches().length}><Text class="text-muted-foreground">{p.prefix() ? "No matching names." : "No folders or supported sources here."}</Text></If>
      <If when={p.matches().length > pageSize}><View class="flex-row gap-2">
        <Button disabled={!p.page()} onPress={() => p.page.set(p.page() - 1)}><Text>Previous</Text></Button>
        <Text>{`${p.page() + 1} / ${Math.ceil(p.matches().length / pageSize)}`}</Text>
        <Button disabled={(p.page() + 1) * pageSize >= p.matches().length} onPress={() => p.page.set(p.page() + 1)}><Text>Next</Text></Button>
      </View></If>
    </If>
  </View>;
}

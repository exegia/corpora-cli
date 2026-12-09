import { ScrollBoxRenderable, TextAttributes, type Renderable } from "@opentui/core";
import { useKeyboard, useRenderer, useTerminalDimensions, type JSX, type BoxProps } from "@opentui/solid";
import { createEffect, createMemo, createSignal, For, Show, type Accessor } from "solid-js";
import { colorScheme } from "./reactivity";
import themes from "./theme.json";

export type ViewRef = { focus(): void; reveal(options?: { animated: boolean }): void };
type Widget = {
  children?: JSX.Element; class?: string; classList?: Record<string, boolean>;
  style?: { width?: number | string; color?: string; cursor?: string };
  accessibilityLabel?: string; ref?: (ref: ViewRef) => void;
  focusable?: boolean; tabStop?: boolean; selected?: boolean; disabled?: boolean; busy?: boolean; role?: string;
  captureKeys?: string[] | "none";
  onKeyDown?: (event: { key: string; defaultPrevented: boolean }) => void;
  onPress?: () => void;
};
type Editor = Widget & {
  background?: string;
  value: string; placeholder?: string; onChange: (event: { value: string }) => void;
  onBlur?: () => void; onSubmit?: () => void; onEditKey?: (key: string) => boolean;
};

const controls = new WeakMap<Renderable, Widget>();
const editors = new WeakMap<Renderable, Editor>();
const [active, setActive] = createSignal<Renderable | null>(null);
const [dimensions, setDimensions] = createSignal({width: 80, height: 24});
export const windowSize = dimensions;

function ancestors(node: Renderable | null): Renderable[] {
  const path = [];
  for (let parent = node; parent; parent = parent.parent) path.push(parent);
  return path;
}
function reveal(node: Renderable) {
  for (const parent of ancestors(node.parent)) {
    if (parent instanceof ScrollBoxRenderable) parent.scrollChildIntoView(node);
  }
}
function attach(node: Renderable, props: Widget) {
  controls.set(node, props);
  node.on("focused", () => { setActive(node); reveal(node); });
  node.on("blurred", () => { if (active() === node) setActive(null); });
  props.ref?.({ focus: () => node.focus(), reveal: () => reveal(node) });
}
function focusOrder(root: Renderable): Renderable[] {
  if (!root.visible) return [];
  const control = controls.get(root);
  const items = control && root.focusable && !control.disabled && control.tabStop !== false ? [root] : [];
  return items.concat(root.getChildren().flatMap(focusOrder));
}
export function installNavigation(shortcuts: Record<string, () => void>, enabled = () => true) {
  const renderer = useRenderer();
  const size = useTerminalDimensions();
  createEffect(() => setDimensions(size()));
  useKeyboard(event => {
    if (!enabled()) return;
    const node = renderer.currentFocusedRenderable;
    const editor = node && editors.get(node);
    const key = event.name;
    if (event.ctrl || event.meta || event.super) return;
    if (key === "f4" && shortcuts.f4) { shortcuts.f4(); event.preventDefault(); }
    else if (editor?.onEditKey?.(key)) {
      event.preventDefault();
    } else if (key === "tab") {
      const order = focusOrder(renderer.root);
      const index = node ? order.indexOf(node) : -1;
      const next = index < 0 ? (event.shift ? order.length - 1 : 0)
        : (index + (event.shift ? -1 : 1) + order.length) % order.length;
      order[next]?.focus();
      event.preventDefault();
    } else if (editor && key === "escape") {
      const panel = ancestors(node.parent).find(parent => controls.get(parent)?.focusable);
      (panel || focusOrder(renderer.root)[0])?.focus();
      event.preventDefault();
    } else if (!editor) {
      for (const parent of ancestors(node)) {
        const props = controls.get(parent);
        if (Array.isArray(props?.captureKeys) && props.captureKeys.includes(key)) {
          props.onKeyDown?.({key: "Arrow" + key[0].toUpperCase() + key.slice(1), defaultPrevented: true});
          event.preventDefault();
          return;
        }
      }
      const button = node && controls.get(node);
      if ((key === "return" || key === "space") && button?.onPress && !button.disabled) {
        button.onPress();
        event.preventDefault();
      } else {
        const action = shortcuts[event.sequence === "?" ? "shift+/" : key === "slash" ? "/" : key];
        if (action) { action(); event.preventDefault(); }
      }
    }
  });
}

function tokens(props: Widget) {
  return (props.class || "").split(/\s+/).concat(Object.keys(props.classList || {}).filter(k => props.classList?.[k]));
}
function color(name: string) {
  const palette: Record<string, string | number> = colorScheme() === "light" ? themes.light : themes.dark;
  const value = palette[name];
  return typeof value === "string" ? value : undefined;
}
function classes(props: Widget, node?: Renderable) {
  const path = ancestors(active());
  return tokens(props).flatMap(token => {
    const [state, value] = token.split(":");
    if (!value) return [state];
    if (state === "selected" && props.selected || state === "focus" && active() === node
      || state === "focus-within" && node && path.includes(node)) return [value];
    return [];
  });
}
function layout(props: Widget, node?: Renderable): BoxProps {
  const names = classes(props, node);
  const has = (name: string) => names.includes(name);
  const last = (prefix: string) => names.filter(n => n.startsWith(prefix)).at(-1)?.slice(prefix.length);
  const bg = last("bg-");
  const width = props.style?.width as BoxProps["width"];
  return {
    width, minWidth: 0, flexGrow: has("flex-1") ? 1 : 0, flexShrink: has("flex-1") ? 1 : 0,
    flexBasis: has("flex-1") ? 0 : "auto", flexDirection: has("flex-row") ? "row" : "column",
    alignItems: has("items-center") ? "center" : undefined,
    alignSelf: has("self-start") ? "flex-start" : undefined,
    flexWrap: has("flex-wrap") ? "wrap" : "no-wrap",
    columnGap: Math.min(2, Number(last("gap-") || 0)), rowGap: has("gap-4") ? 1 : 0,
    paddingX: Number(last("px-") || last("p-") || 0) > 0 ? 1 : 0,
    border: has("border") ? true : has("border-t") ? ["top"] : has("border-b") ? ["bottom"] : has("border-l") ? ["left"] : false,
    ...(names.some(c => ["border", "border-b", "border-l", "border-t"].includes(c)) ? {
      focusedBorderColor: color("primary"),
      borderColor: color(has("border-primary") ? "primary" : has("border-destructive") ? "destructive" : "border"),
    } : {}),
    backgroundColor: bg && bg !== "transparent" ? color(bg) : "transparent",
  };
}
function identifier(props: Widget) { return props.accessibilityLabel ? "label:" + props.accessibilityLabel : undefined; }
export function View(props: Widget) {
  const [node, setNode] = createSignal<Renderable>();
  return <box {...layout(props, node())} id={identifier(props)} focusable={!!props.focusable && !props.disabled}
    ref={ref => { attach(ref, props); setNode(ref); }}
    onMouseDown={event => {
      if (!props.disabled && props.onPress) { node()?.focus(); props.onPress(); event.stopPropagation(); }
    }}>{props.children}</box>;
}
export function Scroll(props: Widget & { keyboard?: boolean; resetKey?: string }) {
  let box: ScrollBoxRenderable;
  createEffect(() => { if (props.resetKey) box?.scrollTo(0); });
  return <scrollbox ref={node => {
    box = node;
    if (props.keyboard) attach(node, {});
  }} flexGrow={1} flexBasis={0} minHeight={0} focusable={!!props.keyboard} scrollX={false}>{props.children}</scrollbox>;
}
export function Text(props: Widget) {
  const names = () => classes(props);
  const fg = () => names().find(c => c.startsWith("text-"))?.slice(5);
  return <text id={identifier(props)} flexGrow={names().includes("flex-1") ? 1 : 0}
    flexShrink={1} minWidth={0}
    fg={props.style?.color || color(fg() === "muted" ? "muted-foreground" : fg() || "foreground")}
    bg={color(names().find(c => c.startsWith("bg-"))?.slice(3) || "")}
    attributes={(names().some(c => ["font-bold","font-semibold"].includes(c)) ? TextAttributes.BOLD : 0)
      | (names().includes("underline") ? TextAttributes.UNDERLINE : 0)}>
    {props.children}
  </text>;
}
export function Button(props: Widget & { highlightFocus?: boolean }) {
  return <View {...props} focusable class={(props.class || "") + (props.highlightFocus === false ? "" : " focus:bg-pane-selection")}>{props.children}</View>;
}
export function Checkbox(props: Widget & {checked: boolean; onChange: (event: {checked: boolean}) => void}) {
  return <Button {...props} class="flex-row gap-1" onPress={() => props.onChange({checked: !props.checked})}>
    <Text>{props.checked ? "[x]" : "[ ]"}</Text>{props.children}
  </Button>;
}
export function Input(props: Editor) {
  return <input id={identifier(props)} ref={node => {
    createEffect(() => {
      node.focusable = !props.disabled;
      if (props.disabled && node.focused) node.blur();
    });
    attach(node, props);
    editors.set(node, props);
    node.on("blurred", () => props.onBlur?.());
  }} flexGrow={1} minWidth={1} value={props.value} placeholder={props.placeholder}
    textColor={color("foreground")} focusedTextColor={color("foreground")}
    backgroundColor={color(props.background ?? "prompt")} focusedBackgroundColor={color(props.background ?? "prompt")}
    onInput={value => { if (!props.disabled && value !== props.value) props.onChange({value}); }} onSubmit={() => props.onSubmit?.()} />;
}

export function If<T>(props: {when: T; else?: JSX.Element; children: JSX.Element | ((value: Accessor<NonNullable<T>>) => JSX.Element)}) {
  return <Show when={props.when} fallback={props.else}>{value => {
    const child = props.children;
    return typeof child === "function" ? child(value) : child;
  }}</Show>;
}
export function Each<T>(props: {of: readonly T[]; key: string | ((item: T) => string | number);
  children: (item: Accessor<T>, index: Accessor<number>) => JSX.Element}) {
  const keys = createMemo(() => props.of.map((item, index) => typeof props.key === "function"
    ? props.key(item) : props.key === "index" ? index : String(item[props.key as keyof T])));
  return <For each={keys()}>{(_, index) => props.children(() => props.of[index()], index)}</For>;
}

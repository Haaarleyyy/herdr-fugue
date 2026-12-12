// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
// 预览面板：跟随当前空间第一个终端的实时目录，读一个文件并渲染。
// Markdown 走 TextView.markdown（带格式），图片走 image()，其余按纯文本 / 代码。
// 和「文件」面板共用同一个选中文件：写 shared("preview.path")。

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex, Editor, EditorState, TextView } from "gpui-base";
import { exec, panes, props, readTextFile, settings, shared, spaces, theme, window } from "herdr";

const PATH_KEY = "preview.path";

const LANG = { ts: "js", tsx: "js", mts: "js", cts: "js", jsx: "js", mjs: "js", toml: "yaml", jsonc: "json", svelte: "html", vue: "html" };
const IMAGE_EXT = new Set(["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "ico", "avif"]);
const MD_EXT = new Set(["md", "markdown", "mdx"]);

const extOf = (path) => (path?.includes(".") ? path.split(".").pop().toLowerCase() : "");

// 当前空间第一个终端的目录。
function rootFolder() {
  const space = spaces().find((s) => s.active);
  if (!space) return null;
  const desk = panes().find(p => p.focused && p.mod === "fg-studio");
  if (desk) return shared("fg-studio.nav."+desk.tab)?.folder || null;
  const tabs = new Set((space.tabs ?? []).map((c) => c.id));
  const pane = panes().find((p) => tabs.has(p.tab) && p.cwd);
  return pane?.cwd ?? space.folder ?? null;
}

const joinPath = (root, path) => {
  if (!path) return null;
  if (path.startsWith("/")) return path;
  return `${root.replace(/\/+$/, "")}/${path}`;
};

const baseName = (path) => (path ?? "").replace(/\/+$/, "").split("/").pop() || path;

export default class Preview extends View {
  init(_props, cx) {
    this.cx = cx;
    this.code = null;
    this.text = null;
    this.error = null;
    this.loaded = null; // { root, path } 已加载的那一份
    this.loading = false;
    // 跟随 shared 的选中文件变化（不能在 render 里 spawn）。
    cx.timer.every(400, cx => {
      const want = this.wanted();
      const key = want ? want.full : null;
      if (key === this.wantKey) return;
      this.wantKey = key;
      this.load(cx);
      cx.notify();
    });
  }

  // 需要一个能读的绝对路径：优先用顶栏选中、且不在仓库外。
  wanted() {
    const raw = shared(PATH_KEY);
    if (typeof raw !== "string" || !raw) return null;
    const root = rootFolder();
    if (!root) return null;
    return { root, path: raw, full: joinPath(root, raw) };
  }

  release() {
    this.code?.release();
    this.code = null;
  }

  load(cx) {
    const want = this.wanted();
    if (!want) {
      this.release();
      this.text = this.file = this.error = null;
      this.loaded = null;
      return;
    }
    if (this.loaded && this.loaded.full === want.full && !this.error) return;
    this.loaded = { full: want.full };
    this.file = want.path;
    this.root = want.root;
    this.release();
    this.text = null;
    this.error = null;
    const ext = extOf(want.path);
    if (IMAGE_EXT.has(ext)) return; // 图片直接 image() 画，不读文本
    this.loading = true;
    cx.spawn(async (cx) => {
      try {
        const text = await readTextFile(want.full);
        if (this.loaded?.full !== want.full) return;
        if (text === null) { this.error = "此文件已不存在"; return; }
        if (text.includes("\0")) { this.error = "二进制文件 · 无法预览"; return; }
        const t = theme();
        if (MD_EXT.has(ext)) {
          this.text = text.length > 200000 ? text.slice(0, 200000) + "\n\n…（内容已截断）" : text;
        } else {
          this.code = EditorState.new({
            language: LANG[ext] ?? ext,
            readonly: true,
            value: text.length > 400000 ? text.slice(0, 400000) + "\n…（内容已截断）" : text,
            syntax: { keyword: t.ansi5, string: t.ansi2, comment: t.dim, function: t.ansi4, type: t.ansi3, number: t.ansi1, constant: t.ansi6 },
          });
        }
      } catch (e) {
        if (this.loaded?.full === want.full) this.error = "无法读取此文件（二进制、过大或不可读）";
      } finally {
        if (this.loaded?.full === want.full) this.loading = false;
        cx.notify();
      }
    });
  }

  empty(t, root, bare) {
    return v_flex().flex_1().min_h(0).items_center().justify_center().p(18).gap(6)
      .child(svg("mods/fg-preview/file.svg").size(28).text_color(t.dim))
      .child(div().text_size(12).text_color(t.dim).child(root ? "在「文件」里点一个文件查看预览" : "没有文件夹"));
  }

  body(t, want, bare) {
    if (!want) return this.empty(t, rootFolder(), bare);
    const ext = extOf(want.path);

    if (IMAGE_EXT.has(ext)) {
      return v_flex().flex_1().min_h(0).items_center().justify_center().p(16)
        .child(div().flex_1().min_h(0).flex().items_center().justify_center()
          .child(image(want.full).max_w_full().max_h_full().object_fit("contain")));
    }
    if (this.error) {
      return v_flex().flex_1().min_h(0).items_center().justify_center().p(18)
        .child(div().text_size(12).text_color(t.dim).child(this.error));
    }
    if (this.text !== null && this.text !== undefined) {
      return v_flex().id("preview-md").flex_1().min_h(0).overflow_y_scrollbar().p(14)
        .child(TextView.markdown(`preview-md-${want.path}`, this.text).selectable(true));
    }
    if (this.code) {
      return v_flex().id("preview-code").flex_1().min_h(0)
        .child(Editor.new(this.code).font_family(settings().font_family).text_size(settings().font_size).flex_1().min_h(0));
    }
    return v_flex().flex_1().min_h(0).items_center().justify_center().p(18)
      .child(div().text_size(12).text_color(t.dim).child(this.loading ? "正在加载…" : "无内容"));
  }

  render(cx) {
    const t = theme();
    const bare = props()?.bare === true;
    const want = this.wanted();
    const root = rootFolder();
    const name = want ? baseName(want.path) : root ? baseName(root) : "";
    return v_flex().id("preview").size_full().min_h(0).overflow_hidden()
      .text_color(t.foreground).text_size(13)
      .when(!bare, (el) => el.rounded(10).bg(t.background).border_1().border_color(t.border))
      .child(h_flex().h(bare ? 32 : 42).flex_none().px(14).gap(8).items_center()
        .when(bare, (el) => el.text_size(12.5))
        .when(!bare, (el) => el.border_b(1).border_color(t.border))
        .child((bare ? div().font_medium() : div().font_semibold()).child("预览"))
        .child(div().flex_1().min_w(0).truncate().text_right().text_size(bare ? 12.5 : 12)
          .text_color(t.dim).child(name ?? "")))
      .child(this.body(t, want, bare));
  }
}

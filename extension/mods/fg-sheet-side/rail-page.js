// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
// 侧边栏显示哪一页，与 fg-rail 共用同一个 shared 键。
// （mod 之间不能互相 import 文件，所以这里各存一份。）

import { shared } from "herdr";

export const PAGE_KEY = "fg.sidebar.page";

// 三页对应空间列表的三种分组方式：
//   projects —— 按仓库（项目）分组
//   spaces   —— 平铺，不带分组
//   machines —— 按机器分组（Herdr 原版在多机时的样子）
export const PAGES = [
  { id: "desktop", label: "赋格 · 工作台", icon: "desktop" },
  { id: "projects", label: "项目", icon: "folder" },
  { id: "spaces", label: "工作空间", icon: "layers" },
  { id: "usage", label: "模型用量", icon: "usage" },
  { id: "agents", label: "代理", icon: "terminal" },
  { id: "machines", label: "工作设备", icon: "monitor" },
];

export const currentPage = () => {
  const page = shared(PAGE_KEY);
  return PAGES.some((p) => p.id === page) ? page : "desktop";
};

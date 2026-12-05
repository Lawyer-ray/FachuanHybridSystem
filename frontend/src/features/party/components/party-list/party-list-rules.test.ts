/**
 * 列表表头的排序规则（`party-list-rules.ts`）—— 全部是纯函数，所以用 node 环境跑。
 *
 * 为什么值得单独钉：排序白名单只有 `name_asc` / `case_desc` / `updated_desc` / `updated_asc`
 * 四个值，姓名与案件数**没有反向值**（后端也不认 `name_desc` / `case_asc`）。所以这两列
 * 第二次点击必须回到默认序，不能「在界面上假装能排一个后端不存在的方向」——
 * 那种 bug 的表现是「点了一下，列表顺序没变」，没人会怀疑是前端在发一个后端忽略的参数。
 */

import { describe, expect, it } from "vitest";

import { PAGE_SIZE_OPTIONS, sortState } from "./party-list-rules";

describe("PAGE_SIZE_OPTIONS", () => {
  it("与地址栏白名单是同一套三档（多一档就是「选了不生效」的死选项）", () => {
    expect(PAGE_SIZE_OPTIONS).toEqual([20, 50, 100]);
  });
});

describe("updated 列：唯一有正反两向的一列", () => {
  it("当前是按最近更新 → 再点是按最早更新", () => {
    expect(sortState("updated", "updated_desc")).toEqual({
      ariaSort: "descending",
      next: "updated_asc",
      title: "再点一次按最早更新排序",
    });
  });

  it("当前是按最早更新（升序态）→ 再点回最近更新", () => {
    expect(sortState("updated", "updated_asc")).toEqual({
      ariaSort: "ascending",
      next: "updated_desc",
      title: "再点一次按最近更新排序",
    });
  });

  it("当前排的是别的列 → 第一次点回到最近更新", () => {
    expect(sortState("updated", "name_asc")).toEqual({
      ariaSort: "none",
      next: "updated_desc",
      title: "按最近更新排序",
    });
  });
});

describe("name 列：只有 name_asc，没有 name_desc", () => {
  it("未激活 → 去 name_asc，aria-sort 为 none", () => {
    expect(sortState("name", "updated_desc")).toEqual({
      ariaSort: "none",
      next: "name_asc",
      title: "按姓名排序",
    });
  });

  it("已按姓名升序 → 再点回默认序（不是 name_desc）", () => {
    const state = sortState("name", "name_asc");
    expect(state.ariaSort).toBe("ascending");
    expect(state.next).toBe("updated_desc");
    expect(state.next).not.toBe("name_desc");
  });

  it("别的列激活时不算激活态", () => {
    expect(sortState("name", "case_desc").ariaSort).toBe("none");
  });
});

describe("cases 列：只有 case_desc，没有 case_asc", () => {
  it("未激活 → 去 case_desc，标题写明「含已结案」（表头只写「案件」会让人以为是未结案数）", () => {
    expect(sortState("cases", "updated_desc")).toEqual({
      ariaSort: "none",
      next: "case_desc",
      title: "按案件数排序（含已结案）",
    });
  });

  it("已按案件数降序 → 再点回默认序（不是 case_asc）", () => {
    const state = sortState("cases", "case_desc");
    expect(state.ariaSort).toBe("descending");
    expect(state.next).toBe("updated_desc");
    expect(state.next).not.toBe("case_asc");
  });
});

describe("不变量：任何一列的 next 都必须落在后端承认的四个值里", () => {
  const ALLOWED = ["name_asc", "case_desc", "updated_desc", "updated_asc"];
  const COLUMNS = ["name", "cases", "updated"] as const;
  const STATES = [
    "name_asc",
    "case_desc",
    "updated_desc",
    "updated_asc",
  ] as const;

  it("12 种组合全部只会产出白名单里的值", () => {
    for (const column of COLUMNS) {
      for (const current of STATES) {
        expect(ALLOWED).toContain(sortState(column, current).next);
      }
    }
  });

  it("ariaSort 只会是三个合法值之一", () => {
    for (const column of COLUMNS) {
      for (const current of STATES) {
        expect(["ascending", "descending", "none"]).toContain(
          sortState(column, current).ariaSort,
        );
      }
    }
  });
});

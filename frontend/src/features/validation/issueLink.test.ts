import { describe, expect, it } from "vitest";

import type { TableSpec, ValidationIssue } from "../../api/types";
import { issueFixLink } from "./issueLink";

function spec(table: string, extra: Partial<TableSpec> = {}): TableSpec {
  return {
    table,
    gtfs_file: `${table}.txt`,
    resource: table.replace(/_/g, "-"),
    label: table,
    single_row: false,
    primary_gtfs_id: `${table.replace(/s$/, "")}_id`,
    ...extra,
  } as TableSpec;
}

const SPECS = new Map<string, TableSpec>([
  ["stops", spec("stops", { label: "停留所" })],
  ["trips", spec("trips", { label: "便" })],
  ["feed_info", spec("feed_info", { label: "フィード情報", single_row: true, resource: "feed-info" })],
]);

function issue(extra: Partial<ValidationIssue>): ValidationIssue {
  return {
    id: 1,
    severity: "ERROR",
    code: "SOME_CODE",
    message: "",
    entity_table: null,
    entity_pk: null,
    entity_gtfs_id: null,
    filename: null,
    line_number: null,
    column_name: null,
    context: {},
    link: null,
    ...extra,
  };
}

describe("issueFixLink", () => {
  it("行が分かる指摘は、表を ?f=pk で 1 行に絞って開く（表画面が読む形式）", () => {
    const link = issueFixLink(5, issue({ entity_table: "stops", entity_pk: 42 }), SPECS);
    expect(link?.path).toBe("/datasets/5/tables/stops?f=pk:eq:42");
  });

  it("重複は GTFS ID で絞って 2 行を並べる", () => {
    const link = issueFixLink(
      5,
      issue({ code: "DUPLICATE_GTFS_ID", entity_table: "stops", entity_pk: 42, entity_gtfs_id: "S 1" }),
      SPECS,
    );
    expect(link?.path).toBe("/datasets/5/tables/stops?f=stop_id:eq:S%201");
  });

  it("専用画面のある表はその画面へ", () => {
    expect(issueFixLink(5, issue({ entity_table: "trips", entity_pk: 7 }), SPECS)?.path).toBe(
      "/datasets/5/trips/7",
    );
  });

  it("1 行しか持てない表は設定画面へ", () => {
    expect(issueFixLink(5, issue({ filename: "feed_info.txt" }), SPECS)?.path).toBe(
      "/datasets/5/feed-info",
    );
  });

  it("空のファイルは「行を追加」へ", () => {
    const link = issueFixLink(5, issue({ code: "EMPTY_FILE", filename: "stops.txt" }), SPECS);
    expect(link).toEqual({ path: "/datasets/5/tables/stops", label: "停留所に行を追加" });
  });

  it("知らない表へはリンクを作らない。仕様の読み込み前（null）は作る", () => {
    expect(issueFixLink(5, issue({ entity_table: "unknown", entity_pk: 1 }), SPECS)).toBeNull();
    expect(issueFixLink(5, issue({ entity_table: "unknown", entity_pk: 1 }), null)?.path).toBe(
      "/datasets/5/tables/unknown?f=pk:eq:1",
    );
  });
});

// 类型导入使用检查（QA-T01-01）：验证 S02/S06/S07 类型可从公开入口导入，
// 由 tsc --noEmit（tsconfig include tests/**/*.ts）覆盖。非测试文件，node --test 不运行。
import type {
  AuthorPackage,
  CompiledPackage,
  PlayerView,
  Presentation,
  MatchSnapshot,
  RuntimeRecord,
  Element,
  Asset,
} from "../src/rules-v1/types.ts";

export function makeAuthorPackage(): AuthorPackage {
  return {
    schemaVersion: "0.1.0",
    semanticVersion: "1.0.0",
    packageId: "pkg",
    revision: 0,
    definitions: [{ kind: "region", id: "hand" }],
  };
}

export function makeCompiledPackage(): CompiledPackage {
  return {
    schemaVersion: "0.1.0",
    semanticVersion: "1.0.0",
    packageId: "pkg",
    authorDigest: "abc",
    compilerVersion: "0.1.0",
  };
}

export function makePlayerView(): PlayerView {
  return {
    matchId: "m1",
    observerRef: { matchId: "m1", kind: "player", instanceId: "p1" },
    revision: 0,
    viewGeneration: 0,
  };
}

export function makePresentation(): Presentation {
  const el: Element = { id: "e", kind: "button", x: 0, y: 0, width: 10, height: 10, zIndex: 0 };
  return { canvas: { width: 100, height: 100 }, elements: [el] };
}

export function makeSnapshot(): MatchSnapshot {
  return { matchId: "m1", packageRef: {}, semanticVersion: "1.0.0", revision: 0, lifecycle: "playing" };
}

export function makeRecord(): RuntimeRecord {
  return { id: "r1", matchId: "m1", revision: 0, kind: "fact" };
}

export function makeAsset(): Asset {
  return { assetId: "a1", mediaType: "image/png", contentDigest: "abc", packagePath: "a.png" };
}

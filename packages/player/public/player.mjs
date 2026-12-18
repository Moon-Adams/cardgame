const VERSION = "player-platform/1";
const MAX_MESSAGE_BYTES = 64 * 1024 * 1024;
const RESPONSE_TIMEOUT_MS = 60_000;

const unknown = {
  kind: "unknown",
  message: "未收到可确认的对局回执。重新导入可能另建一局。",
};
const tooLarge = {
  kind: "error",
  message: "文件太大，请缩小素材后重新导出。",
};

const isId = (value) =>
  typeof value === "string" && /^\S(?:.*\S)?(?![\s\S])/u.test(value);

async function encodeFile(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const encoded = [];
  // Keep intermediate chunks on Base64 triplet boundaries.
  const chunkSize = 24 * 1024;
  try {
    for (let offset = 0; offset < bytes.length; offset += chunkSize) {
      const chunk = bytes.subarray(offset, offset + chunkSize);
      encoded.push(btoa(String.fromCharCode(...chunk)));
    }
    return encoded.join("");
  } finally {
    bytes.fill(0);
  }
}

function readCreateReply(reply, response, requestId) {
  if (reply?.version !== VERSION || reply.operation !== "create" ||
      reply.requestId !== requestId) {
    return unknown;
  }
  if (reply.ok === false) {
    const { code, path, message } = reply.error ?? {};
    if (isId(code) && typeof path === "string" &&
        typeof message === "string" && message.trim()) {
      return { kind: "error", code, path, message };
    }
    return unknown;
  }

  const { matchId, packageDigest } = reply.game ?? {};
  const { seatLabel, progress, handoffId } = reply.screen ?? {};
  const { takeToken, recoveryToken } = reply;
  if (!response.ok || reply.ok !== true || reply.phase !== "handoff" ||
      !isId(matchId) || typeof packageDigest !== "string" ||
      !/^sha256:[a-f0-9]{64}(?![\s\S])/u.test(packageDigest) ||
      !isId(seatLabel) || typeof progress !== "string" || !isId(handoffId) ||
      !isId(takeToken) || !isId(recoveryToken)) {
    return unknown;
  }

  return {
    kind: "handoff",
    game: { matchId, packageDigest },
    screen: { seatLabel, progress, handoffId },
    takeToken,
    recoveryToken,
  };
}

export async function importPackage(file, { signal } = {}) {
  if (file.size === 0) {
    return { kind: "error", message: "文件为空，请选择完整的对局包。" };
  }
  const requestId = crypto.randomUUID();
  const request = { version: VERSION, operation: "create", requestId };
  const envelopeSize = JSON.stringify({ ...request, packageBase64: "" }).length;
  if (envelopeSize + 4 * Math.ceil(file.size / 3) > MAX_MESSAGE_BYTES) {
    return tooLarge;
  }

  let packageBase64;
  try {
    packageBase64 = await encodeFile(file);
  } catch {
    return { kind: "error", message: "无法读取这个文件，请确认文件可用后重选。" };
  } finally {
    file = null;
  }

  try {
    if (signal?.aborted) return unknown;
    const pending = fetch("/api/player", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...request, packageBase64 }),
      signal,
    });
    packageBase64 = null;
    const response = await pending;
    if (signal?.aborted) return unknown;
    if (response.status === 413) return tooLarge;
    const reply = await response.json();
    return signal?.aborted ? unknown : readCreateReply(reply, response, requestId);
  } catch {
    return unknown;
  }
}

const STORAGE_KEY = "cardgame.player.session";
const MEDIA_TYPES = new Set(["image/png", "image/jpeg"]);

function id(value) {
  return isId(value) ? value : null;
}

function loadSession() {
  try {
    const { game, handoffId, recoveryToken, seatToken, takeToken, pendingId } =
      JSON.parse(sessionStorage.getItem(STORAGE_KEY)) ?? {};
    if (!id(game?.matchId) || !/^sha256:[a-f0-9]{64}$/u.test(game?.packageDigest ?? "") ||
        !id(handoffId) || !id(recoveryToken)) return null;
    return {
      game: { matchId: game.matchId, packageDigest: game.packageDigest },
      handoffId, recoveryToken,
      ...(id(seatToken) ? { seatToken } : id(takeToken) ? { takeToken } : {}),
      ...(id(seatToken) && id(pendingId) ? { pendingId } : {}),
    };
  } catch {
    return null;
  }
}

function saveSession(session) {
  try {
    if (session) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(session));
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // The current tab can continue when browser storage is unavailable.
  }
}

function isNeutral(screen) {
  return id(screen?.seatLabel) && id(screen?.handoffId) && typeof screen.progress === "string";
}

function parseReply(reply, request) {
  if (reply?.version !== request.version || reply.operation !== request.operation ||
      reply.requestId !== request.requestId) return null;
  if (reply.ok === false && id(reply.error?.code) && typeof reply.error.message === "string" &&
      typeof reply.error.path === "string" && reply.error.code !== "INVALID_REPLY") return reply;
  if (reply.ok !== true || reply.game?.matchId !== request.matchId ||
      reply.game?.packageDigest !== request.packageDigest) return null;
  if (reply.phase === "handoff") {
    if (!isNeutral(reply.screen)) return null;
    return request.operation === "handoff" ||
      (["submit", "recover"].includes(request.operation) && id(reply.takeToken) && id(reply.receiptId)) ? reply : null;
  }
  const { view, actions } = reply;
  if (!["playing", "result"].includes(reply.phase) || ["handoff", "recover"].includes(request.operation) ||
      view?.schemaVersion !== "player-view/1" || view.matchId !== request.matchId ||
      view.observerRef?.kind !== "player" || view.observerRef.matchId !== request.matchId ||
      !id(view.observerRef.instanceId) || !id(view.snapshotId) ||
      !Number.isSafeInteger(view.revision) || view.revision < 0 ||
      !Number.isSafeInteger(view.viewGeneration) || view.viewGeneration < 0 ||
      !Array.isArray(view.visibleObjects) || !Array.isArray(view.visibleRegions) ||
      !Array.isArray(actions) || actions.some(action =>
        !id(action.actionId) || !id(action.windowId) || !id(action.label) || !Array.isArray(action.fields)) ||
      (request.operation === "take" && !id(reply.seatToken)) ||
      (request.operation === "submit" && !id(reply.receiptId))) return null;
  return reply;
}

async function sendPlayer(request, signal) {
  try {
    const response = await fetch("/api/player", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
      signal,
    });
    if (!response.ok) return null;
    const reply = await response.json();
    return signal.aborted ? null : parseReply(reply, request);
  } catch {
    return null;
  }
}

function node(document, tag, className, content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (content != null) element.textContent = content;
  return element;
}

function addFace(document, element, style = {}, assets, label) {
  for (const color of ["color", "backgroundColor"]) {
    if (/^#[0-9a-f]{6}$/iu.test(style[color])) element.style[color] = style[color];
  }
  if (Number.isFinite(style.fontSize) && style.fontSize > 0) element.style.fontSize = style.fontSize + "px";
  if (style.shape === "ellipse") element.style.borderRadius = "50%";
  const asset = Object.hasOwn(assets, style.imageAssetId) ? assets[style.imageAssetId] : null;
  if (MEDIA_TYPES.has(asset?.mediaType) && typeof asset.dataBase64 === "string" && /^[A-Za-z0-9+/]+={0,2}$/u.test(asset.dataBase64)) {
    const image = node(document, "img", "face-image");
    image.alt = style.text || label ? "" : "游戏素材";
    image.src = "data:" + asset.mediaType + ";base64," + asset.dataBase64;
    element.append(image);
  }
  const caption = style.text || label;
  if (caption) element.append(node(document, "span", "face-caption", caption));
}

function layoutScale(width, availableWidth, fit) {
  return fit && availableWidth > 0 ? Math.min(1, availableWidth / width) : 1;
}

function paintLayout(document, container, layout, actions, bindAction) {
  container.replaceChildren();
  const elements = (layout?.elements ?? []).filter(item =>
    [item.x, item.y, item.width, item.height, item.zIndex].every(Number.isFinite) &&
    item.width >= 0 && item.height >= 0 && (!item.actionId || actions.has(item.actionId)));
  if (elements.length === 0) {
    container.hidden = true;
    return null;
  }
  const canvas = node(document, "div", "layout-canvas");
  const width = layout.canvas?.width || elements.reduce((bound, item) => Math.max(bound, item.x + item.width), 1);
  const height = layout.canvas?.height || elements.reduce((bound, item) => Math.max(bound, item.y + item.height), 1);
  canvas.style.width = width + "px";
  canvas.style.height = height + "px";
  for (const item of elements) {
    const action = actions.get(item.actionId);
    const element = node(document, action ? "button" : "div", "layout-element");
    element.dataset.elementId = item.id;
    for (const [property, value] of Object.entries({ left: item.x, top: item.y, width: item.width, height: item.height })) {
      element.style[property] = value + "px";
    }
    element.style.zIndex = String(Math.trunc(item.zIndex));
    if (action) {
      element.type = "button";
      element.setAttribute("aria-label", item.label || action.label);
      element.addEventListener("click", () => bindAction(action, element));
    }
    addFace(document, element, item.style, layout.assets ?? {}, item.label);
    canvas.append(element);
  }
  const stage = node(document, "div", "layout-stage");
  stage.append(canvas);
  container.append(stage);
  container.hidden = false;
  container.scrollTo(0, 0);
  let scale;
  function resize(availableWidth, fit) {
    const next = layoutScale(width, availableWidth, fit);
    if (next === scale) return;
    scale = next;
    stage.style.width = width * scale + "px";
    stage.style.height = height * scale + "px";
    canvas.style.transform = scale === 1 ? "" : "scale(" + scale + ")";
  }
  resize(width, false);
  return { width, resize };
}

const FIELD_LABELS = new Map([
  ["orientation", "朝向"], ["front", "正面"], ["back", "背面"], ["card", "牌"],
  ["rank", "点数"], ["suit", "花色"], ["color", "颜色"], ["value", "数值"],
  ["name", "名称"], ["label", "名称"], ["score", "分数"], ["eventId", "响应选项"],
  ["playerId", "玩家"], ["role", "角色身份"], ["faction", "所属阵营"], ["seat", "选择席位"],
  ["responseCount", "已回应人数"], ["newColor", "选择颜色"], ["reason", "原因"], ["chosen", "选中"],
  ["inspected", "查验对象"], ["eliminated", "出局"], ["winner", "获胜阵营"], ["ballot", "投票轮次"], ["tie", "平票"], ["target", "目标"],
]);

function fieldText(value) {
  if (value === null || value === "") return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  return FIELD_LABELS.get(value) ?? String(value);
}

const RESULT_LABELS = new Map([
  ["reason", "原因"], ["winner", "胜者"], ["faction", "阵营"],
  ["rank", "排名"], ["score", "分数"], ["total", "累计分"],
  ["points", "得分"], ["lifecycle", "对局状态"], ["roundDelta", "本轮得分"], ["roundNumber", "轮次"],
]);
const PLAYER_RESULT_FIELDS = new Set(["rank", "score", "total", "points", "roundDelta"]);

function resultLabel(fieldId, seats, totalLabel) {
  const title = metric => metric === "total" && totalLabel ? totalLabel : RESULT_LABELS.get(metric);
  if (RESULT_LABELS.has(fieldId)) return RESULT_LABELS.get(fieldId);
  const colon = fieldId.indexOf(":");
  if (colon > 0 && colon < fieldId.length - 1) {
    const metric = fieldId.slice(0, colon);
    if (PLAYER_RESULT_FIELDS.has(metric)) {
      const subject = fieldId.slice(colon + 1);
      return (seats?.get(subject) ?? subject) + " · " + title(metric);
    }
  }
  const dot = fieldId.lastIndexOf(".");
  if (dot > 0) {
    const metric = fieldId.slice(dot + 1);
    if (PLAYER_RESULT_FIELDS.has(metric)) {
      const subject = fieldId.slice(0, dot);
      return (seats?.get(subject) ?? subject) + " · " + title(metric);
    }
  }
  return fieldId;
}

function resultText(fieldId, value) {
  if (fieldId === "lifecycle" && value === "ended") return "已结束";
  if (value === null || value === "") return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  return String(value);
}

function renderResult(document, reply, actionsAvailable) {
  const element = id => document.getElementById(id);
  const ended = reply.phase === "result";
  const settling = !ended && reply.view.phase === "settling";
  const result = reply.view.result;
  const final = ended && result?.phase === "final";
  const intermediate = result?.phase === "intermediate";
  const leaders = new Set(["winner", "faction"]);
  const rows = final ? [...result.fields.filter(row => leaders.has(row.fieldId)),
                        ...result.fields.filter(row => !leaders.has(row.fieldId))]
                     : intermediate ? result.fields : [];
  const seats = new Map(Object.entries(reply.layout?.seatLabels ?? {}));
  const settlement = element("player-settlement");
  settlement.hidden = !settling;
  settlement.textContent = settling
    ? (actionsAvailable ? "正在结算。请使用「当前可做」中的动作继续。" : "正在结算。请等候必要步骤完成。")
    : "";

  const section = element("player-result");
  section.hidden = !ended && !intermediate;
  const stageTitle = rows.some(({ fieldId }) => fieldId === "roundNumber" || fieldId.startsWith("roundDelta:"))
    ? "本轮结算" : "阶段结果";
  element("result-title").textContent = final ? "最终结果" : intermediate ? stageTitle : ended ? "对局已结束" : "";
  element("result-ended").hidden = !ended || !intermediate;
  element("result-table").hidden = rows.length === 0;
  element("result-fields").replaceChildren(...rows.map(({fieldId, value}) => {
    const row = node(document, "tr", "");
    row.dataset.fieldId = fieldId;
    const label = node(document, "th", "", resultLabel(fieldId, seats, reply.layout?.turn?.totalLabel));
    label.scope = "row";
    const text = resultText(fieldId, value);
    row.append(label, node(document, "td", "", fieldId === "winner"
      ? text.split("、").map(id => seats.get(id) ?? id).join("、") : text));
    return row;
  }));
  element("start-new-game").hidden = !ended;
}

function nameFrom(fields = []) {
  return fields.find(field => ["name", "label"].includes(field.fieldId) && id(field.value))?.value;
}

function paintRecords(document, container, records, seatLabels, ownId) {
  const seats = new Map(Object.entries(seatLabels ?? {}));
  const rows = [];
  for (const record of records ?? []) {
    if (!record.fields?.length) continue;
    const details = node(document, "dl", "piece-fields");
    for (const { fieldId, value } of record.fields) {
      const label = fieldId.startsWith("votes:") ? fieldId.slice(6) + " 得票"
        : fieldId === "faction" ? FIELD_LABELS.get(fieldId)
        : RESULT_LABELS.get(fieldId) ?? FIELD_LABELS.get(fieldId) ?? fieldId;
      const name = fieldId === "playerId" ? seats.get(value) ?? fieldText(value)
        : fieldId === "ballot" ? (value === 2 ? "再次投票" : "首轮投票") : fieldText(value);
      const text = fieldId === "playerId" && value === ownId ? name + "（你）" : name;
      details.append(node(document, "dt", "", label), node(document, "dd", "", text));
    }
    rows.push(details);
  }
  container.hidden = !rows.length;
  if (rows.length) container.replaceChildren(node(document, "h2", "", "对局消息"), ...rows);
  else container.replaceChildren();
}

function paintHand(document, container, region, layout, names, chooseHandCard) {
  const cards = new Map();
  container.replaceChildren();
  container.hidden = !region;
  if (!region) return cards;

  const heading = node(document, "h3", "", "我的手牌");
  heading.id = "player-hand-title";
  const members = region.members ?? [];
  if (Number.isSafeInteger(region.count)) {
    heading.append(node(document, "span", "piece-count", region.count + " 张"));
  }
  container.append(heading);

  if (members.length) {
    const faces = new Map((layout?.faces ?? []).map(face => [face.ref.instanceId, face.style]));
    const list = node(document, "ul", "hand-cards");
    for (const { target } of members) {
      const cardId = target.kind === "object" ? target.ref?.instanceId : null;
      const item = node(document, "li", "hand-card");
      if (cardId) {
        const name = names.get(cardId) || cardId;
        const button = node(document, "button", "hand-card-button");
        const face = node(document, "span", "hand-card-face");
        button.type = "button";
        button.dataset.handCardId = cardId;
        button.disabled = true;
        button.setAttribute("aria-label", name);
        addFace(document, face, faces.get(cardId), layout?.assets ?? {}, name);
        button.append(face);
        button.addEventListener("click", () => chooseHandCard(cardId, button));
        cards.set(cardId, { button, name });
        item.append(button);
      } else {
        item.append(node(document, "span", "hand-card-unknown", "未知牌"));
      }
      list.append(item);
    }
    container.append(list);
  } else {
    container.append(node(document, "p", "hint", region.count === 0 ? "没有手牌。" : "暂无可见手牌。"));
  }

  const help = node(document, "p", "hand-help hint");
  help.id = "hand-help";
  help.hidden = true;
  container.append(help);
  return cards;
}

function paintRegions(document, container, view, layout, handId) {
  const logicalObjects = new Map(view.visibleObjects.map(row => [row.ref.instanceId, row]));
  const faces = new Map((layout?.faces ?? []).map(face => [face.ref.instanceId, face.style]));
  const used = new Set();
  const regions = [];
  function piece(member) {
    const ref = member.target.ref;
    if (member.target.kind === "position") {
      return node(document, "li", "table-piece hidden-piece", "未知物件 · 位置 " + (member.target.slot + 1));
    }
    if (!ref) return null;
    used.add(ref.instanceId);
    const fields = new Map((logicalObjects.get(ref.instanceId)?.fields ?? []).map(field => [field.fieldId, field]));
    for (const field of member.fields) fields.set(field.fieldId, field);
    const display = [...fields.values()];
    const name = nameFrom(display) || faces.get(ref.instanceId)?.text || ref.instanceId;
    const item = node(document, "li", "table-piece");
    item.dataset.instanceId = ref.instanceId;
    const face = node(document, "div", "piece-face");
    addFace(document, face, faces.get(ref.instanceId), layout?.assets ?? {}, name);
    item.append(face);
    const rows = display.filter(field => !["name", "label"].includes(field.fieldId));
    if (rows.length) {
      const details = node(document, "dl", "piece-fields");
      for (const {fieldId, value} of rows) {
        details.append(node(document, "dt", "", FIELD_LABELS.get(fieldId) ?? fieldId),
          node(document, "dd", "", fieldText(value)));
      }
      item.append(details);
    }
    return item;
  }
  function addRegion(name, members, count, id) {
    const region = node(document, "section", "table-region");
    if (id) region.dataset.regionId = id;
    if (handId && !members.length && Number.isSafeInteger(count)) region.classList.add("table-region-count");
    const heading = node(document, "h3", "", name);
    if (Number.isSafeInteger(count)) heading.append(node(document, "span", "piece-count", count + " 件"));
    region.append(heading);
    if (members.length) {
      const list = node(document, "ul", "table-pieces");
      for (const member of members) {
        const item = piece(member);
        if (item) list.append(item);
      }
      region.append(list);
    } else if (count === 0) {
      region.append(node(document, "p", "hint", "空"));
    } else if (!Number.isSafeInteger(count)) {
      region.append(node(document, "p", "hint", "暂无公开物件"));
    }
    regions.push(region);
  }
  const regionsById = new Map(Object.entries(layout?.regionLabels ?? {}));
  for (const { ref, members = [], count } of view.visibleRegions) {
    if (ref.instanceId === handId) {
      for (const { target } of members) if (target.kind === "object") used.add(target.ref.instanceId);
      continue;
    }
    const top = ref.instanceId === layout?.turn?.topRegion && layout.turn.topCardId
      ? members.findIndex(({ target }) => target.kind === "object" && target.ref?.instanceId === layout.turn.topCardId)
      : -1;
    const shown = top > 0 ? [members[top], ...members.slice(0, top), ...members.slice(top + 1)] : members;
    addRegion(nameFrom(logicalObjects.get(ref.instanceId)?.fields) || regionsById.get(ref.instanceId) || ref.instanceId, shown, count, ref.instanceId);
  }
  const other = view.visibleObjects.filter(row =>
    row.fields.length > 0 && row.ref.kind !== "region" && !used.has(row.ref.instanceId));
  if (other.length) addRegion("其他可见信息", other.map(row => ({
    target: { kind: "object", ref: row.ref }, fields: row.fields,
  })));
  container.replaceChildren(...regions);
}

function showMovementTurn(document, container, movement, seats, ended) {
  const current = seats.get(movement.playerId) ?? movement.playerId;
  const previous = seats.get(movement.lastPlayerId) ?? movement.lastPlayerId;
  const selecting = !ended && Number.isSafeInteger(movement.value);
  const value = selecting ? movement.value : movement.lastValue;
  const title = node(document, "h2", "", ended ? "最后一骰" : selecting ? "选择要走的棋子" : "掷骰回合");
  title.id = "movement-turn-title";
  const die = node(document, "span", "movement-die", Number.isSafeInteger(value) ? String(value) : "—");
  die.id = "movement-die";
  die.setAttribute("aria-label", (selecting ? "当前骰值" : "上一骰") + " " + die.textContent);
  const body = node(document, "div", "movement-turn-copy");
  let message;
  if (ended) {
    message = "对局已结束，可查看棋子的最后位置。";
  } else if (selecting) {
    const canEnter = movement.entryValues?.includes(movement.value);
    message = (current ?? "当前席位") + "掷出了 " + movement.value + " 点。" +
      (canEnter ? "这个点数满足入场条件。" : "这个点数不满足入场条件。") +
      "请从「当前可做」选择一枚可走的棋子。";
  } else {
    const after = new Map([
      ["noMove", "没有可走的棋子。"],
      ["streakLimit", "已达到连续掷骰限制。"],
      ["entered", "棋子已入场。"],
      ["moved", "棋子已移动。"],
    ]);
    const giveTurn = previous && current !== previous;
    const follow = current ? (giveTurn ? "已换到" + current + "，请掷骰。" : "请由" + current + "掷骰。")
      : "请查看当前可做的动作。";
    const outcome = after.get(movement.lastOutcome);
    message = outcome && previous ? previous + "：" + outcome + follow : follow;
  }
  body.append(title, node(document, "p", "", message));
  if (!ended && Number.isSafeInteger(movement.streak) && movement.streak > 0) {
    body.append(node(document, "p", "movement-quiet", "连续触发重掷 " + movement.streak + " 次"));
  }

  const help = node(document, "details", "movement-help");
  const rules = [];
  if (movement.entryValues?.length) rules.push("入场点数：" + movement.entryValues.join("、"));
  if (movement.repeatValues?.length) rules.push("可触发重掷的点数：" + movement.repeatValues.join("、"));
  if (Number.isSafeInteger(movement.streakLimit)) rules.push("连续掷骰限制：" + movement.streakLimit + " 次");
  if (rules.length) {
    help.append(node(document, "summary", "", "查看掷骰规则"));
    const list = node(document, "ul", "");
    for (const line of rules) list.append(node(document, "li", "", line));
    help.append(list);
    body.append(help);
  }
  container.replaceChildren(die, body);
  container.hidden = false;
}

function movementBoard(document, container, view, layout, seats) {
  const movement = layout.movement;
  const labels = new Map(Object.entries(layout.regionLabels ?? {}));
  const regions = new Map(view.visibleRegions.map(row => [row.ref.instanceId, row]));
  const names = projectedNames(view, layout);
  const teamsByPiece = new Map();
  const teamAreas = new Map();
  const entries = new Map();
  const namedHues = new Map([["红", 355], ["黄", 48], ["蓝", 213], ["绿", 139],
    ["橙", 25], ["青", 178], ["紫", 275], ["粉", 331]]);
  const teams = movement.teams.map((team, index) => ({
    ...team,
    color: String(namedHues.get(team.label?.[0]) ?? Math.round((210 + index * 137.5) % 360)),
    label: team.label || seats.get(team.id) || team.id,
  }));

  for (const team of teams) {
    for (const piece of team.pieces ?? []) teamsByPiece.set(piece, team);
    for (const location of new Set([team.home, ...(team.lane ?? []), team.finish])) {
      if (!regions.has(location)) continue;
      const hosts = teamAreas.get(location) ?? new Set();
      hosts.add(team.id);
      teamAreas.set(location, hosts);
    }
    if (team.entry && regions.has(team.entry)) {
      const options = entries.get(team.entry) ?? [];
      options.push(team);
      entries.set(team.entry, options);
    }
  }

  const placements = new Map();
  for (const [regionId, region] of regions) {
    const visible = [];
    for (const { target } of region.members ?? []) {
      if (target.kind === "position") {
        visible.push({ name: "未公开身份的物件" });
      } else if (target.kind === "object" && teamsByPiece.has(target.ref?.instanceId)) {
        const id = target.ref.instanceId;
        visible.push({ id, name: names.get(id) || id, team: teamsByPiece.get(id) });
      }
    }
    placements.set(regionId, visible);
  }

  const collision = new Set(movement.collision ?? []);
  function cell(regionId, caption, index) {
    const tile = node(document, "li", "movement-cell");
    tile.dataset.stopRegionId = regionId;
    if (collision.has(regionId)) {
      tile.dataset.collision = "true";
      tile.title = "此格可触发落点碰撞";
    }
    const title = node(document, "div", "movement-cell-title");
    if (index != null) title.append(node(document, "span", "movement-index", index));
    title.append(node(document, "span", "", caption || labels.get(regionId) || regionId));
    tile.append(title);

    const owners = entries.get(regionId);
    if (owners?.length) {
      tile.append(node(document, "p", "movement-entry", owners.map(team => team.label).join("、") + "入口"));
    }
    const contents = node(document, "ul", "movement-occupants");
    for (const piece of placements.get(regionId) ?? []) {
      const chip = node(document, "li", "movement-pawn", piece.id ? piece.name : "？");
      chip.title = piece.name;
      chip.setAttribute("aria-label", piece.team ? piece.team.label + " · " + piece.name : piece.name);
      if (piece.id) {
        chip.dataset.pawnId = piece.id;
        chip.style.setProperty("--team-hue", piece.team.color);
      } else {
        chip.classList.add("movement-pawn-unknown");
      }
      contents.append(chip);
    }
    if (contents.childElementCount) tile.append(contents);
    return tile;
  }

  const heading = node(document, "h2", "", "棋盘");
  heading.id = "movement-board-title";
  container.replaceChildren(heading);
  const ordered = (movement.order ?? []).filter((id, index, all) => all.indexOf(id) === index && seats.has(id));
  if (ordered.length) {
    const ranking = node(document, "ol", "movement-rankings");
    ranking.id = "movement-rankings";
    ranking.setAttribute("aria-label", "已确定名次");
    ordered.forEach((id, index) => ranking.append(node(document, "li", "", "第 " + (index + 1) + " 名 · " + seats.get(id))));
    container.append(ranking);
  }

  const shared = new Set(movement.stops.filter(regionId => regions.has(regionId) && (teamAreas.get(regionId)?.size ?? 0) !== 1));
  for (const [regionId, teams] of teamAreas) {
    if (teams.size > 1) shared.add(regionId);
  }
  if (shared.size) {
    const track = node(document, "section", "movement-track");
    track.append(node(document, "h3", "", "公共路线"));
    const tiles = node(document, "ol", "movement-track-cells");
    [...shared].forEach((regionId, index) => tiles.append(cell(regionId, null, index + 1)));
    track.append(tiles);
    if ([...shared].some(regionId => collision.has(regionId))) {
      track.append(node(document, "p", "movement-quiet movement-track-key", "虚线格可触发落点碰撞。"));
    }
    container.append(track);
  }

  for (const team of teams) {
    const teamBoard = node(document, "section", "movement-team");
    teamBoard.style.setProperty("--team-hue", team.color);
    const teamTitle = node(document, "h3", "", team.label);
    const arrivals = movement.arrivals ?? {};
    if (Object.hasOwn(arrivals, team.id) && Number.isSafeInteger(arrivals[team.id])) {
      teamTitle.append(node(document, "span", "movement-quiet", "已到达 " + arrivals[team.id] + " 枚"));
    }
    teamBoard.append(teamTitle);
    const tiles = node(document, "ol", "movement-team-cells");
    const local = new Map();
    if (team.home) local.set(team.home, labels.get(team.home) || "起点区");
    for (const [index, regionId] of (team.lane ?? []).entries()) {
      if (!local.has(regionId)) local.set(regionId, labels.get(regionId) || "终区 " + (index + 1));
    }
    if (team.finish) local.set(team.finish, labels.get(team.finish) || "终点");
    for (const [regionId, label] of local) {
      if (teamAreas.get(regionId)?.size === 1) tiles.append(cell(regionId, label));
    }
    if (!tiles.childElementCount) continue;
    teamBoard.append(tiles);
    container.append(teamBoard);
  }
  if (container.childElementCount === (ordered.length ? 2 : 1)) {
    container.append(node(document, "p", "movement-quiet", "本席暂无可见棋位。"));
  }
  container.hidden = false;
}

function paintMovement(document, reply) {
  const { view, layout } = reply;
  const movement = layout?.movement;
  if (!Array.isArray(movement?.stops) || !Array.isArray(movement?.teams)) return false;
  const seats = new Map(Object.entries(layout.seatLabels ?? {}));
  for (const team of movement.teams) {
    if (!seats.has(team.id)) seats.set(team.id, team.label || team.id);
  }
  showMovementTurn(document, document.getElementById("movement-turn"), movement, seats, reply.phase === "result");
  movementBoard(document, document.getElementById("movement-board"), view, layout, seats);
  return true;
}

const OPTION_KINDS = new Set(["card", "piece", "integer", "choice"]);
const FIELD_HELP = new Map([
  ["card", "选择一张牌"], ["piece", "选择一个棋子"],
  ["integer", "输入整数"], ["allocation", "分配数量"],
  ["permutation", "调整顺序"], ["pattern", "选出要提交的牌"],
]);

function optionValue(option) {
  if (option.kind === "object") return option.ref.instanceId;
  if (option.kind === "position") return option.handle;
  return option.value;
}

function optionLabel(option, names, field) {
  if (option.kind === "object") return names.get(option.ref.instanceId) || option.ref.instanceId;
  if (option.kind === "position") return "位置 " + (option.slot + 1);
  if (option.value === "" && field.parameterId === "eventId") return "不响应";
  return fieldText(option.value);
}

function authoredOptionLabel(candidate, index, options, field) {
  if (!["integer", "choice", "choices"].includes(field.kind) || !Array.isArray(field.optionLabels) ||
      field.optionLabels.length !== field.options?.length) return null;
  const sourceIndex = options === field.options ? index : field.options.findIndex(option =>
    option.kind === candidate.kind && Object.is(optionValue(option), optionValue(candidate)));
  const label = field.optionLabels[sourceIndex];
  return typeof label === "string" && label.trim() ? label : null;
}

function selectOptions(document, control, options, names, field) {
  control.replaceChildren(node(document, "option", "", "请选择"));
  control.firstChild.value = "";
  options.forEach((candidate, index) => {
    const label = authoredOptionLabel(candidate, index, options, field) ?? optionLabel(candidate, names, field);
    const option = node(document, "option", "", label);
    option.value = String(index);
    control.append(option);
  });
  control.value = "";
}

function inputControl(document, type) {
  const control = node(document, "input", "field-input");
  control.type = type;
  return control;
}

function fieldError(message, control) {
  throw { message, control };
}

function readInteger(control, min, max) {
  const value = control.valueAsNumber;
  if (!Number.isSafeInteger(value) || value < min || value > max) {
    fieldError("请输入 " + min + " 到 " + max + " 之间的整数。", control);
  }
  return value;
}

function renderField(document, field, names, index, handParameter) {
  const referencesCard = option => option.kind === "object" ||
    (handParameter && field.parameterId === handParameter && option.kind === "value" && typeof option.value === "string");
  const group = node(document, "fieldset", "action-field");
  group.dataset.parameterId = field.parameterId;
  const suppliedLabel = typeof field.label === "string" ? field.label.trim() : "";
  const title = suppliedLabel || (FIELD_LABELS.get(field.parameterId) ?? FIELD_HELP.get(field.kind) ??
    (field.dependsOn ? "选择对应选项" : field.parameterId));
  group.append(node(document, "legend", "", title));
  const options = field.options ?? [];
  if (field.kind === "integer" && options.length === 0 && !field.dependsOn) {
    const control = inputControl(document, "number");
    control.setAttribute("aria-label", title);
    control.min = String(field.minimum);
    control.max = String(field.maximum);
    control.step = "1";
    group.append(control);
    return { group, read: () => readInteger(control, field.minimum, field.maximum) };
  }
  if (OPTION_KINDS.has(field.kind)) {
    const control = node(document, "select", "field-input");
    control.setAttribute("aria-label", title);
    let visibleOptions = options;
    selectOptions(document, control, visibleOptions, names, field);
    group.append(control);
    return {
      group,
      selected: () => control.value ? optionValue(visibleOptions[Number(control.value)]) : undefined,
      handOptions() {
        return new Map(visibleOptions.flatMap((option, index) => referencesCard(option) ? [[
          optionValue(option), { selected: control.value === String(index), choose: () => { control.value = String(index); } },
        ]] : []));
      },
      read() {
        if (!control.value) fieldError("请为「" + title + "」选择一个选项。", control);
        return optionValue(visibleOptions[Number(control.value)]);
      },
      update(options) {
        if (visibleOptions !== options) {
          visibleOptions = options;
          selectOptions(document, control, options, names, field);
        }
        group.hidden = options.length === 0;
      },
    };
  }

  if (field.kind === "allocation" || field.kind === "pattern" || field.kind === "choices") {
    const allocation = field.kind === "allocation";
    if (allocation) group.append(node(document, "p", "hint", "合计 " + field.total));
    const controls = options.map((candidate, optionIndex) => {
      const control = inputControl(document, allocation ? "number" : "checkbox");
      control.id = "field-" + index + "-option-" + optionIndex;
      if (allocation) {
        control.value = "0";
        control.min = "0";
        control.max = String(field.total);
        control.step = "1";
      }
      const label = node(document, "label", "field-option");
      label.htmlFor = control.id;
      const text = authoredOptionLabel(candidate, optionIndex, options, field) ?? optionLabel(candidate, names, field);
      label.append(node(document, "span", "", text), control);
      group.append(label);
      return { value: optionValue(candidate), control, card: referencesCard(candidate) };
    });
    return { group, handOptions() {
      if (allocation) return new Map();
      return new Map(controls.filter(option => option.card).map(({ value, control }) => [
        value, { selected: control.checked, choose: () => { control.checked = !control.checked; } },
      ]));
    }, read() {
      if (allocation) {
        const counts = controls.map(({ value, control }) => [value, readInteger(control, 0, field.total)]);
        if (counts.reduce((total, [, count]) => total + count, 0) !== field.total) {
          fieldError("分配总数须等于 " + field.total + "。", controls[0]?.control);
        }
        return Object.fromEntries(counts);
      }
      const members = controls.filter(({ control }) => control.checked).map(({ value }) => value);
      if (field.kind === "choices") {
        const min = field.minItems ?? 1, max = field.maxItems ?? controls.length;
        if (members.length < min || members.length > max) {
          fieldError("请选择 " + min + " 至 " + max + " 项。", controls[0]?.control);
        }
        return members;
      }
      if (!members.length) fieldError("请至少选择一张牌。", controls[0]?.control);
      return { members };
    } };
  }

  if (field.kind === "permutation") {
    const list = node(document, "ol", "order-options");
    const rows = options.map(candidate => {
      const label = optionLabel(candidate, names, field);
      const item = node(document, "li", "order-option");
      const up = node(document, "button", "button secondary", "上移");
      const down = node(document, "button", "button secondary", "下移");
      up.type = down.type = "button";
      up.setAttribute("aria-label", label + "上移");
      down.setAttribute("aria-label", label + "下移");
      item.append(node(document, "span", "", label), up, down);
      return { item, up, down, value: optionValue(candidate) };
    });
    function draw() {
      rows.forEach(({ item, up, down }, at) => {
        up.disabled = at === 0;
        down.disabled = at === rows.length - 1;
        list.append(item);
      });
    }
    for (const row of rows) {
      for (const [control, delta] of [[row.up, -1], [row.down, 1]]) {
        control.addEventListener("click", () => {
          const at = rows.indexOf(row);
          [rows[at], rows[at + delta]] = [rows[at + delta], rows[at]];
          draw();
          (control.disabled ? delta < 0 ? row.down : row.up : control).focus();
        });
      }
    }
    draw();
    group.append(list);
    return { group, read: () => rows.map(row => row.value) };
  }

  group.append(node(document, "p", "hint", "当前页面不能填写该参数。"));
  return { group, unsupported: true };
}

const EMPTY_OPTIONS = [];

function projectedNames(view, layout) {
  const names = new Map(view.visibleObjects.map(row => [row.ref.instanceId, nameFrom(row.fields)]));
  for (const face of layout?.faces ?? []) {
    if (face.style?.text) names.set(face.ref.instanceId, face.style.text);
  }
  return names;
}

function candidateControls(document, fields, names, destination, handParameter) {
  const controls = new Map(fields.map((field, index) => [
    field.parameterId, renderField(document, field, names, index, handParameter),
  ]));
  function update() {
    for (const field of fields) {
      if (!field.dependsOn) continue;
      const value = controls.get(field.dependsOn)?.selected?.();
      const byCandidate = field.optionsByCandidate ?? {};
      const options = value !== undefined && Object.hasOwn(byCandidate, value)
        ? byCandidate[value] : EMPTY_OPTIONS;
      controls.get(field.parameterId)?.update?.(options);
    }
  }
  const groups = [...controls.values()].map(control => control.group);
  for (const group of groups) group.addEventListener("change", update);
  destination.replaceChildren(...groups);
  update();

  return {
    supported: [...controls.values()].every(control => !control.unsupported),
    handOptions(cards) {
      const choices = [...controls.values()].filter(control => !control.group.hidden && control.handOptions)
        .map(control => new Map([...control.handOptions()].filter(([id]) => cards.has(id))))
        .filter(options => options.size > 0);
      return choices.length === 1 ? choices[0] : null;
    },
    chooseHand(option) {
      option.choose();
      update();
    },
    read: () => Object.fromEntries([...controls]
      .filter(([, control]) => !control.group.hidden)
      .map(([name, control]) => [name, control.read()])),
  };
}

let currentHandoff = null;

export function getCurrentHandoff() {
  return currentHandoff ? structuredClone(currentHandoff) : null;
}

function handoffProgress(value) {
  const ratio = /^(\d+)\/(\d+)$/u.exec(value ?? "");
  if (!ratio) return value ?? "";
  const submitted = Number(ratio[1]);
  const total = Number(ratio[2]);
  if (!Number.isSafeInteger(submitted) || !Number.isSafeInteger(total) ||
      submitted > total || total === 0) return value;
  return "已提交 " + submitted + " 人，共 " + total + " 人";
}

function mountPlayer(document) {
  const element = id => document.getElementById(id);
  const picker = element("package-file");
  const choose = element("choose-package");
  const importPanel = element("import-panel");
  const handoffPanel = element("handoff-panel");
  const playerPanel = element("player-panel");
  const newImport = element("new-import");
  const takeSeat = element("take-seat");
  const retry = element("retry-request");
  const problem = element("import-problem");
  const form = element("action-form");
  const fields = element("action-fields");
  const actionError = element("action-error");
  const submitButton = element("submit-action");
  const layoutPanel = element("player-layout");
  const regionDetails = element("movement-region-details");
  const fitLayout = element("fit-layout");
  const guide = element("action-guide");
  const handPanel = element("player-hand");
  const handSelection = element("hand-selection");

  let session = loadSession();
  let screen = null;
  let activeRequest = null;
  let table = null;
  let selectedAction = null;
  let retryRequest = null;
  let layoutDisplay = null;
  let fitBoard = false;
  let handCards = new Map();
  let handActions = new Map();
  choose.disabled = false;

  function resizeLayout() {
    if (!layoutDisplay) return;
    const width = layoutPanel.clientWidth;
    const canFit = width > 0 && layoutDisplay.width > width;
    fitLayout.hidden = !canFit;
    fitLayout.setAttribute("aria-pressed", String(canFit && fitBoard));
    layoutDisplay.resize(width, canFit && fitBoard);
  }

  function syncHand() {
    if (!handCards.size) return;
    const choices = selectedAction?.controls.handOptions(handCards);
    const selected = [];
    for (const [id, { button, name }] of handCards) {
      const pressed = selectedAction?.handId === id || choices?.get(id)?.selected === true;
      const enabled = choices ? choices.has(id) : handActions.has(id);
      button.disabled = !enabled;
      button.setAttribute("aria-pressed", String(pressed));
      if (pressed) selected.push(name);
    }
    handSelection.hidden = selected.length === 0;
    const hints = table?.layout?.turn?.cardHints ?? {};
    const hint = selectedAction?.handId && Object.hasOwn(hints, selectedAction.handId)
      ? hints[selectedAction.handId] : "";
    handSelection.textContent = hint || (selected.length ? "已选 · " + selected.join("、") : "");
    const help = element("hand-help");
    help.hidden = false;
    help.textContent = choices ? "可在手牌中选择，核对后再提交。"
      : handActions.size ? "有描边的牌可以选择，核对后再提交。"
      : "可用的操作会列在「当前可做」。";
  }

  function pickHandCard(cardId, button) {
    if (!table || activeRequest) return;
    const choices = selectedAction?.controls.handOptions(handCards);
    if (choices) {
      const option = choices.get(cardId);
      if (!option) return;
      selectedAction.controls.chooseHand(option);
      resetDraft();
      actionError.hidden = true;
      syncHand();
      return;
    }
    const action = handActions.get(cardId);
    if (action) bindAction(action, button, cardId);
  }

  function resetDraft() {
    if (!selectedAction?.secret) return;
    delete selectedAction.draft;
    submitButton.textContent = "暂选并核对";
    element("action-title").textContent = selectedAction.action.label;
  }

  function hideForm() {
    fields.removeEventListener?.("change", resetDraft);
    submitButton.textContent = "提交动作";
    element("cancel-action").textContent = "取消";
    fields.replaceChildren();
    actionError.textContent = "";
    actionError.hidden = true;
    element("action-title").textContent = "";
    form.hidden = true;
    element("player-actions").hidden = false;
    guide.hidden = !table?.actions.some(action => action.fields.length);
    selectedAction = null;
    handSelection.hidden = true;
    handSelection.textContent = "";
    syncHand();
  }

  function clearPrivate() {
    table = null;
    layoutDisplay = null;
    handCards = new Map();
    handActions = new Map();
    handPanel.replaceChildren();
    handPanel.hidden = true;
    hideForm();
    for (const id of ["player-layout", "player-regions", "player-records", "player-actions", "player-status", "player-seat", "player-settlement", "result-title", "result-fields", "movement-turn", "movement-board"]) {
      element(id).replaceChildren();
    }
    layoutPanel.hidden = true;
    element("movement-board").hidden = true;
    element("movement-turn").hidden = true;
    element("movement-turn").classList.remove("turn-summary");
    regionDetails.open = false;
    element("layout-heading").hidden = true;
    fitLayout.hidden = true;
    element("player-result").hidden = true;
    element("player-settlement").hidden = true;
    element("player-status").hidden = true;
    playerPanel.hidden = true;
  }

  function persist(next) {
    session = next;
    saveSession(next);
  }

  function neutral(title, note, { canTake = false, canRetry = false, busy = false, focus = true } = {}) {
    clearPrivate();
    importPanel.hidden = true;
    handoffPanel.hidden = false;
    const heading = element("handoff-title");
    heading.textContent = title;
    element("handoff-seat").textContent = screen?.seatLabel ?? "";
    const progress = handoffProgress(screen?.progress);
    element("handoff-progress").textContent = progress;
    element("handoff-details").hidden = !screen;
    element("handoff-progress-row").hidden = !progress;
    element("handoff-note").textContent = note;
    const next = element("handoff-next");
    const recipient = screen ? screen.seatLabel + "玩家" : "接手席位的玩家";
    next.textContent = canTake
      ? "请由" + recipient + "确认。如有可用动作，会列在桌面上的「当前可做」。" : "";
    next.hidden = !canTake;
    takeSeat.hidden = !canTake;
    takeSeat.disabled = busy;
    takeSeat.textContent = session?.seatToken ? "确认并查看桌面" : screen ? screen.seatLabel + "接手" : "接手对局";
    retry.hidden = !canRetry;
    retry.disabled = busy;
    newImport.disabled = busy;
    if (focus) heading.focus();
  }

  function request(version, operation, payload, requestId = crypto.randomUUID()) {
    return { version, operation, requestId, ...session.game, ...payload };
  }

  async function runNext(message) {
    if (activeRequest) return undefined;
    const controller = new AbortController();
    activeRequest = controller;
    const timeout = setTimeout(() => controller.abort(), RESPONSE_TIMEOUT_MS);
    const reply = await sendPlayer(message, controller.signal).finally(() => clearTimeout(timeout));
    if (controller !== activeRequest) return undefined;
    activeRequest = null;
    return reply;
  }

  function applyHandoff(reply, note = "游戏已就绪。") {
    retryRequest = null;
    screen = reply.screen;
    const { game, takeToken } = reply;
    const recoveryToken = reply.recoveryToken ?? session.recoveryToken;
    persist({ game, recoveryToken, takeToken, handoffId: screen.handoffId });
    currentHandoff = { kind: "handoff", game, screen, takeToken, recoveryToken };
    neutral("等候交接", note, { canTake: true });
  }

  function bindAction(action, source, handId = null) {
    if (!table || activeRequest || !table.actions.includes(action)) return;
    if (!action.fields.length && !handId) {
      void submit(action, {});
      return;
    }
    hideForm();
    const controls = candidateControls(document, action.fields, projectedNames(table.view, table.layout), fields,
                                       table.layout?.turn?.handParameter);
    const secret = table.view.visibleRecords.some(row => row.eventCode === "roles/1");
    const linked = [...handActions].filter(([, candidate]) => candidate === action);
    selectedAction = { action, controls, source, secret, handId: handId ?? (linked.length === 1 ? linked[0][0] : null) };
    if (secret) {
      submitButton.textContent = "暂选并核对";
      element("cancel-action").textContent = "撤回选择";
      fields.addEventListener("change", resetDraft);
    }
    if (handId && !secret) submitButton.textContent = "确认提交";
    submitButton.disabled = !controls.supported;
    element("action-title").textContent = action.label;
    form.hidden = false;
    element("player-actions").hidden = Boolean(handId);
    guide.hidden = true;
    syncHand();
    element("action-title").focus();
  }

  function renderView(reply) {
    clearPrivate();
    retryRequest = null;
    currentHandoff = null;
    table = reply;
    const { view, layout } = reply;
    const labels = new Map((layout?.elements ?? []).filter(item => item.actionId && item.label)
      .map(item => [item.actionId, item.label]));
    for (const action of reply.actions) action.label = labels.get(action.actionId) || action.label;
    const actions = new Map(reply.actions.map(action => [action.actionId, action]));
    const hand = layout?.turn?.handId
      ? view.visibleRegions.find(region => region.ref.instanceId === layout.turn.handId)
      : null;
    handCards = paintHand(document, handPanel, hand, layout, projectedNames(view, layout), pickHandCard);
    const mapping = layout?.turn?.cardActions ?? {};
    for (const cardId of handCards.keys()) {
      const authorized = Object.hasOwn(mapping, cardId) ? actions.get(mapping[cardId]) : null;
      if (authorized) handActions.set(cardId, authorized);
    }
    syncHand();
    const available = element("player-actions");
    for (const action of actions.values()) {
      const actionButton = node(document, "button", actions.size === 1 ? "button primary" : "button secondary", action.label);
      actionButton.type = "button";
      actionButton.dataset.actionId = action.actionId;
      actionButton.addEventListener("click", () => bindAction(action, actionButton));
      available.append(actionButton);
    }
    const quiet = reply.phase === "result" || view.phase === "settling";
    element("empty-actions").hidden = actions.size > 0 || quiet;
    guide.hidden = !reply.actions.some(action => action.fields.length);
    element("actions-title").hidden = actions.size === 0 && quiet;
    renderResult(document, reply, actions.size > 0);
    layoutDisplay = paintLayout(document, layoutPanel, layout, actions, bindAction);
    element("layout-heading").hidden = !layoutDisplay;
    const hasMovement = paintMovement(document, reply);
    if (!hasMovement) {
      const summary = element("movement-turn");
      const own = view.observerRef.instanceId;
      const roles = (view.visibleRecords ?? []).filter(row => row.eventCode === "roles/1")
        .map(row => Object.fromEntries(row.fields.map(f => [f.fieldId, f.value])));
      const identity = roles.find(row => row.playerId === own && row.role);
      if (layout?.turn || identity) {
        const heading = node(document, "h2", "", layout?.turn?.title ?? ("你的身份 · " + identity.role));
        heading.id = "movement-turn-title";
        summary.append(heading);
        const lines = [...(layout?.turn?.lines ?? [])];
        if (identity) {
          const mates = roles.filter(row => row.role && row.playerId !== own);
          if (mates.length) lines.push("可见身份 · " + mates.map(row => row.playerId + " " + row.role).join("、"));
          const out = roles.filter(row => row.eliminated).map(row => row.eliminated);
          if (out.length) lines.push("已出局 · " + out.join("、"));
          const checks = roles.filter(row => row.inspected && row.faction);
          if (checks.length) lines.push("查验结果 · " + checks.map(row => row.inspected + " " + row.faction).join("、"));
        }
        const words = layout?.turn ? node(document, "div", "turn-lines") : summary;
        for (const text of lines) words.append(node(document, "p", "movement-help", text));
        if (words !== summary) {
          summary.classList.add("turn-summary");
          summary.append(words);
        }
        summary.hidden = false;
      }
    }
    element("movement-region-summary").hidden = !hasMovement;
    regionDetails.open = !hasMovement;
    paintRegions(document, element("player-regions"), view, layout, hand?.ref.instanceId);
    const records = element("player-records");
    paintRecords(document, records, view.visibleRecords, layout?.seatLabels, view.observerRef.instanceId);
    element("player-controls").hidden = quiet && actions.size === 0 && !hand;
    const ownSeat = view.observerRef.instanceId;
    const seatName = new Map(Object.entries(layout?.seatLabels ?? {})).get(ownSeat);
    element("player-seat").textContent = "当前席位 · " + (screen?.seatLabel ?? seatName ?? ownSeat);
    if (reply.receiptId) {
      element("player-status").textContent = "动作已提交。";
      element("player-status").hidden = false;
    }
    handoffPanel.hidden = true;
    playerPanel.hidden = false;
    resizeLayout();
    element(reply.phase === "result" ? "result-title" : "player-title").focus();
  }

  function canOpen() {
    return Boolean(session?.seatToken || session?.takeToken);
  }

  function clearPending() {
    const { pendingId, ...credentials } = session;
    persist(credentials);
  }

  async function runPlay(message) {
    if (!session || activeRequest) return;
    retryRequest = message;
    const isSubmit = message.operation === "submit";
    neutral(isSubmit ? "正在提交动作" : "正在打开桌面",
      isSubmit ? "请等候回执，再决定是否交接设备。" : "正在确认当前席位。", { busy: true });
    const reply = await runNext(message);
    if (reply === undefined) return;
    if (!reply || (isSubmit && reply.ok === false && reply.error.code === "STORE_FAILED")) {
      neutral(isSubmit ? "等待动作回执" : "暂时无法打开桌面",
        isSubmit ? "使用原请求重试以确认动作结果，请勿再次提交相同动作。"
          : "未收到确认，请重试当前请求。",
        { canRetry: true });
      return;
    }
    retryRequest = null;
    if (!reply.ok) {
      if (isSubmit) {
        clearPending();
        const note = reply.error.code === "INVALID_ARGUMENTS" ? "这组选项不符合当前规则。请返回桌面重新选择。"
          : "这次操作无法继续。请查看当前桌面或重新确认交接。";
        neutral("请确认对局进度", note, { canTake: canOpen() });
      } else {
        void restore(reply.error.code === "NOT_AVAILABLE");
      }
      return;
    }
    if (reply.phase === "handoff") {
      applyHandoff(reply, "上一步已提交，请把设备交给接手玩家。");
    } else {
      if (reply.seatToken) {
        const { takeToken, pendingId, ...credentials } = session;
        persist({ ...credentials, seatToken: reply.seatToken });
      } else if (session.pendingId) {
        clearPending();
      }
      renderView(reply);
    }
  }

  async function submit(action, values) {
    if (!table || !session?.seatToken || activeRequest) return;
    const { snapshotId, revision, viewGeneration } = table.view;
    const message = request(VERSION, "submit", {
      seatToken: session.seatToken, actionId: action.actionId, windowId: action.windowId,
      snapshotId, revision, viewGeneration, arguments: values,
    });
    persist({ ...session, pendingId: message.requestId });
    await runPlay(message);
  }

  async function recoverHandoff(message) {
    retryRequest = message;
    neutral("正在恢复交接", "正在确认上一笔动作是否已换席。", { busy: true });
    const reply = await runNext(message);
    if (reply === undefined) return;
    if (!reply) {
      neutral("暂时无法恢复交接", "请用同一请求号重试。", { canRetry: true });
      return;
    }
    retryRequest = null;
    if (reply.ok && reply.phase === "handoff") {
      applyHandoff(reply, "已恢复上一笔动作的交接，请把设备交给接手玩家。");
      return;
    }
    const { takeToken, seatToken, pendingId, ...credentials } = session;
    persist(credentials);
    neutral("无法接手当前席位", "上一笔交接已失效，可重新导入对局包。");
  }

  async function restore(rejectedCredential = false) {
    if (!session || activeRequest) return;
    currentHandoff = null;
    const message = request(VERSION, "handoff", { recoveryToken: session.recoveryToken });
    retryRequest = null;
    neutral("恢复对局", "正在读取交接信息。", { busy: true, focus: false });
    const reply = await runNext(message);
    if (reply === undefined) return;
    if (!reply || !reply.ok) {
      neutral("暂时无法恢复对局", "请确认玩家服务已启动后重试。", { canRetry: true });
      return;
    }
    screen = reply.screen;
    if (screen.handoffId !== session.handoffId && session.seatToken && session.pendingId) {
      void recoverHandoff(request("player-receipt/1", "recover", {
        seatToken: session.seatToken,
      }, session.pendingId));
      return;
    }
    if (screen.handoffId !== session.handoffId || rejectedCredential) {
      const { takeToken, seatToken, pendingId, ...credentials } = session;
      persist(credentials);
    }
    neutral("等候交接",
      canOpen() ? "已找到当前对局。" : "此页的接手凭据已失效，可重新导入对局包。",
      { canTake: canOpen() });
  }

  function showIssue(result, fileName) {
    const title = element("problem-title");
    title.textContent = result.kind === "unknown" ? "未确认是否建局" : "无法导入对局包";
    element("problem-file").textContent = fileName;
    element("problem-message").textContent = result.message;
    element("problem-path").textContent = result.path ?? "";
    element("problem-path-row").hidden = !result.path;
    element("problem-code").textContent = result.code ?? "";
    element("problem-code-row").hidden = !result.code;
    element("problem-details").hidden = !result.path && !result.code;
    problem.hidden = false;
    title.focus();
  }

  async function startImport(file) {
    activeRequest?.abort();
    const controller = new AbortController();
    activeRequest = controller;
    const fileName = file.name;
    problem.hidden = true;
    for (const key of ["problem-file", "problem-title", "problem-message", "problem-path", "problem-code"]) {
      element(key).textContent = "";
    }
    element("import-status").hidden = false;
    choose.disabled = true;
    element("pending-file").textContent = " · " + fileName;
    const timeout = setTimeout(() => controller.abort(), RESPONSE_TIMEOUT_MS);
    const pending = importPackage(file, { signal: controller.signal });
    file = null;
    const result = await pending.finally(() => clearTimeout(timeout));
    if (activeRequest !== controller) return;
    activeRequest = null;
    element("import-status").hidden = true;
    element("pending-file").textContent = "";
    choose.disabled = false;

    if (result.kind === "handoff") applyHandoff(result);
    else {
      choose.textContent = "重新选择对局包";
      showIssue(result, fileName);
    }
  }

  fitLayout.addEventListener("click", () => {
    fitBoard = !fitBoard;
    layoutPanel.scrollTo(0, 0);
    resizeLayout();
  });
  if (typeof ResizeObserver === "function") {
    const resize = new ResizeObserver(resizeLayout);
    resize.observe(layoutPanel);
  } else {
    window.addEventListener("resize", resizeLayout);
  }
  choose.addEventListener("click", () => picker.click());
  picker.addEventListener("change", () => {
    const file = picker.files?.[0];
    picker.value = "";
    if (file) void startImport(file);
  });
  takeSeat.addEventListener("click", () => {
    if (session?.seatToken) {
      void runPlay(request(VERSION, "view", { seatToken: session.seatToken }));
    } else if (session?.takeToken) {
      void runPlay(request(VERSION, "take", { takeToken: session.takeToken }));
    }
  });
  retry.addEventListener("click", () => {
    if (!retryRequest) void restore();
    else if (retryRequest.operation === "recover") void recoverHandoff(retryRequest);
    else void runPlay(retryRequest);
  });
  element("cover-table").addEventListener("click", () => {
    neutral("桌面已遮住", "席位内容已遮住。", { canTake: canOpen() });
  });
  fields.addEventListener("change", syncHand);
  form.addEventListener("submit", event => {
    event.preventDefault();
    if (!selectedAction?.controls.supported || activeRequest) return;
    let values;
    try {
      values = selectedAction.controls.read();
    } catch (error) {
      actionError.textContent = error.message ?? "请核对动作参数。";
      actionError.hidden = false;
      error.control?.focus();
      return;
    }
    if (selectedAction.secret && selectedAction.draft !== JSON.stringify(values)) {
      // Unconfirmed private choices stay solely on this seat's open form.
      selectedAction.draft = JSON.stringify(values);
      const selected = Array.from(fields.querySelectorAll('select, input[type="checkbox"]:checked'), control =>
        control.selectedOptions?.[0]?.textContent ?? control.closest("label")?.querySelector("span")?.textContent)
        .filter(Boolean);
      element("action-title").textContent = "暂选 · " + selected.join("、") + "（可改选）";
      actionError.hidden = true;
      submitButton.textContent = "确认并交接";
      submitButton.focus();
      return;
    }
    void submit(selectedAction.action, values);
  });
  element("cancel-action").addEventListener("click", () => {
    const source = selectedAction?.source;
    hideForm();
    source?.focus();
  });
  function returnToImport() {
    clearPrivate();
    persist(null);
    screen = null;
    retryRequest = null;
    currentHandoff = null;
    element("handoff-seat").textContent = "";
    element("handoff-progress").textContent = "";
    element("handoff-next").textContent = "";
    problem.hidden = true;
    choose.textContent = "选择对局包";
    handoffPanel.hidden = true;
    importPanel.hidden = false;
    choose.focus();
  }
  newImport.addEventListener("click", returnToImport);
  element("start-new-game").addEventListener("click", returnToImport);
  window.addEventListener("pagehide", () => {
    activeRequest?.abort();
    activeRequest = null;
    retryRequest = null;
    currentHandoff = null;
    if (session) neutral("恢复对局", "请由当前席位的玩家确认。", { focus: false });
    else {
      element("import-status").hidden = true;
      element("pending-file").textContent = "";
      choose.disabled = false;
    }
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted) {
      session = loadSession();
      if (session) void restore();
    }
  });
  if (session) void restore();
}

if (typeof document !== "undefined") mountPlayer(document);

"""Formal player presentation assembled from a single authorized I6 projection."""
from __future__ import annotations

from ..runtime import turn_policy

import base64
import math
import re
from typing import TYPE_CHECKING

from ..model.identity import ObjectRef
from .player_actions import actions_for_seat, seat_view

if TYPE_CHECKING:
    from .player_service import ActiveMatch

_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def _finite(value) -> bool:
    if type(value) is int:
        return abs(value) <= 2**53 - 1
    return type(value) is float and math.isfinite(value)


def _positive(value) -> bool:
    return _finite(value) and value > 0


def _style(raw, match, assets, media_types):
    if not isinstance(raw, dict):
        return {}
    out = {}
    if isinstance(raw.get("text"), str):
        out["text"] = raw["text"]
    for key in ("color", "backgroundColor"):
        value = raw.get(key)
        if isinstance(value, str) and _COLOR.fullmatch(value):
            out[key] = value
    if _positive(raw.get("fontSize")):
        out["fontSize"] = raw["fontSize"]
    if raw.get("shape") in ("ellipse", "rectangle"):
        out["shape"] = raw["shape"]
    asset_id = raw.get("imageAssetId")
    if isinstance(asset_id, str) and asset_id in match.package.assets and asset_id in media_types:
        out["imageAssetId"] = asset_id
        if asset_id not in assets:
            assets[asset_id] = {
                "mediaType": media_types[asset_id],
                "dataBase64": base64.b64encode(match.package.assets[asset_id]).decode("ascii"),
            }
    return out


def _appearance(forms, form_id, face_id):
    for form in forms:
        if form["formId"] == form_id:
            return next((face["style"] for face in form["faces"] if face["faceId"] == face_id), None)
    return None


def _authorized_faces(match, view, materials, assets, media_types):
    rt = match.runtime
    visible = {row["ref"]["instanceId"] for row in view["visibleObjects"]}
    faces = []
    for region in view["visibleRegions"]:
        for member in region.get("members", ()):
            target = member["target"]
            if target["kind"] != "object" or target["ref"]["instanceId"] not in visible:
                continue
            orientation = next((field["value"] for field in member["fields"]
                                if field["fieldId"] == "orientation"), None)
            if orientation not in ("front", "back"):
                continue
            ref = target["ref"]
            instance = ref["instanceId"]
            definition = rt.state.material_instances.get(instance)
            forms = materials.get(definition, ())
            actual_form = rt.state.cardForms.get(instance)
            if actual_form is not None:
                face_ids = ("front", "default") if orientation == "front" else ("back",)
                raw = next((style for face_id in face_ids
                            if (style := _appearance(forms, actual_form, face_id)) is not None), None)
            else:
                raw = _appearance(forms, orientation, "default")
                if raw is None:
                    raw = _appearance(forms, orientation, orientation)
            if raw is not None:
                faces.append({"ref": ref, "style": _style(raw, match, assets, media_types)})
    return faces


def _actor_can_see(presentation, element_id, player):
    for row in presentation.actorVisibility:
        if not isinstance(row, dict) or not isinstance(row.get("elementId"), str):
            return False
        if row["elementId"] == element_id:
            actors = row.get("actors")
            if not isinstance(actors, list) or player not in actors:
                return False
    return True


def _unresolved_elements(presentation):
    # These author fields have no released player binding shape.
    blocked = set()
    for row in (*presentation.objectBindings, *presentation.resultBindings):
        if not isinstance(row, dict) or not isinstance(row.get("elementId"), str):
            return None
        blocked.add(row["elementId"])
    return blocked


def _elements(match, player, actions, materials, assets, media_types):
    presentation = match.package.presentation
    if presentation is None:
        return []
    unresolved = _unresolved_elements(presentation)
    if unresolved is None:
        return []
    by_name = {alias: action for action in actions for alias in action.aliases}
    elements = []
    for element in presentation.elements:
        if element.id in unresolved or not _actor_can_see(presentation, element.id, player):
            continue
        if not all(_finite(number) for number in
                   (element.x, element.y, element.width, element.height, element.zIndex)):
            continue
        binding = element.binding or {}
        if binding.keys() - {"invocationSpecId", "appearance"}:
            continue
        action = None
        if "invocationSpecId" in binding:
            key = binding["invocationSpecId"]
            action = by_name.get(key) if isinstance(key, str) else None
            if action is None:
                continue
        elif element.kind == "button":
            continue
        raw = element.style or {}
        if "appearance" in binding:
            appearance = binding["appearance"]
            forms = materials.get(appearance["definitionRef"]["id"], ())
            raw = _appearance(forms, appearance["formId"], appearance["faceId"])
            if raw is None:
                continue
        outgoing = {"id": element.id, "kind": element.kind, "x": element.x, "y": element.y,
                    "width": element.width, "height": element.height, "zIndex": element.zIndex,
                    "style": _style(raw, match, assets, media_types)}
        if action is not None:
            caption = (element.style or {}).get("text")
            outgoing.update(actionId=action.action_id,
                            label=caption if isinstance(caption, str) and caption.strip() else action.label)
        elements.append(outgoing)
    return elements


def _visible_labels(match, view):
    """Use only regions and score subjects already present in this seat's view."""
    regions = {row["ref"]["instanceId"] for row in view["visibleRegions"]}
    names = {r.id: r.name for r in match.package.authorPackage.definitions
             if r.kind == "region" and r.id in regions and r.name and r.name != r.id}
    subjects = set()
    for field in (view.get("result") or {}).get("fields", ()):
        key = field["fieldId"]
        if key == "winner" and isinstance(field["value"], str):
            subjects.update(field["value"].split("、"))
        elif key.partition(":")[0] in {"total", "roundDelta", "rank", "points", "score"}:
            subjects.add(key.partition(":")[2])
    seats = {s.player_id: s.seat_id for s in match.seats
             if s.player_id in subjects and s.seat_id != s.player_id}
    return {k: v for k, v in (("regionLabels", names), ("seatLabels", seats)) if v}


def _movement_layout(match, view):
    """Use the seat's actual visible regions for positions, including shared stops."""
    from ..runtime import movement_turn
    rt = match.runtime
    rule = movement_turn.rule(rt, match.cursor.flow_id, match.cursor.state_id)
    if not rule:
        return {}
    board = rt.state
    state = movement_turn.state(board, rule)
    visible = {row["ref"]["instanceId"] for row in view["visibleRegions"]}
    pieces = {obj["ref"]["instanceId"] for obj in view["visibleObjects"] if obj["ref"]["kind"] == "pawn"}
    regions = {row["locationId"]: row["regionId"] for row in rule["stops"] if row["regionId"] in visible}
    seats = {s.player_id: s.seat_id for s in match.seats}
    teams = []
    paths = {row["playerId"]: row["pieces"][0]["branch"]["paths"][0]["locations"] for row in rule["players"]}
    for team in rule["players"]:
        key = team["playerId"]
        lane = [regions[k] for k in paths[key][1:-1] if k in regions and
                all(k not in path for other, path in paths.items() if other != key)]
        teams.append(dict(id=key, label=seats[key], lane=lane, home=team["homeRegion"] if team["homeRegion"] in visible else None,
                          entry=regions.get(team["entryLocation"]), finish=regions.get(team["pieces"][0]["branch"]["finish"]),
                          pieces=[x["id"] for x in team["pieces"] if x["id"] in pieces]))
    landing = next((p for p in rt.compiled.readPlans if p.get("kind") == "landing/1"
                    and p["mapId"] == rule["mapId"]), {})
    data = {k: state[k] for k in ("playerId", "value", "lastPlayerId", "lastValue", "streak")}
    data.update({k: rule[k] for k in ("entryValues", "repeatValues", "streakLimit")})
    data.update(lastOutcome=state.get("lastOutcome"), stops=list(regions.values()), teams=teams,
                order=list(state.get("order", ())), arrivals={team["id"]: state.get("arrivals", {}).get(team["id"], 0)
                          for team in teams} if rule.get("rankPlayers") else {},
                collision=[regions[k] for k in landing.get("locations", ()) if k in regions])
    return {"seatLabels": seats, "movement": data}


def _layout(match, player, view, actions):
    author = match.package.authorPackage
    media_types = {asset.assetId: asset.mediaType for asset in author.assets}
    materials = {row.id: (row.body or {}).get("appearance", {}).get("forms", ())
                 for row in author.definitions if row.kind == "material"}
    assets = {}
    faces = _authorized_faces(match, view, materials, assets, media_types)
    labels = _visible_labels(match, view)
    labels.update(_movement_layout(match, view))
    if policy := turn_policy.rule(match.runtime, match.cursor.flow_id):
        turn = turn_policy.public_view(match.runtime, policy, player)
        visible = {row["ref"]["instanceId"] for row in view["visibleObjects"] if row["ref"]["kind"] == "card"}
        direct = {action.invocation_spec_id[5:]: action.action_id for action in actions
                  if action.kind == "policy" and action.invocation_spec_id.startswith("play/")
                  and action.invocation_spec_id[5:] in visible}
        if direct:
            turn["cardActions"] = direct
        hand = next((s.get("handId") for s in policy["rules"]["seats"] if s["playerId"] == player), None)
        if hand and any(row["ref"]["instanceId"] == hand for row in view["visibleRegions"]):
            turn["handId"] = hand
            key = getattr(turn_policy.component(policy), "HAND_PARAMETER", None)
            if key and any(field["parameterId"] == key for action in actions for field in action.fields):
                turn["handParameter"] = key
        if policy["rules"]["kind"] == "match-discard/1":
            if policy["rules"].get("effects") and direct:
                from ..runtime.match_discard import _effect_text
                direction = match.runtime.responses[turn_policy.STATE]["direction"]
                turn["cardHints"] = {key: hint for key in direct
                                     if (hint := _effect_text(match.runtime, match.runtime.state, policy,
                                                              key, player, direction))}
            pile = policy["rules"]["discard"]
            top = match.runtime.state.region(pile).members[-1]
            if top in visible and any(row["ref"]["instanceId"] == pile for row in view["visibleRegions"]):
                turn.update(topRegion=pile, topCardId=top)
        labels["turn"] = turn
        labels["seatLabels"] = {seat.player_id: seat.seat_id for seat in match.seats}
    if match.package.presentation is None and not faces and not labels:
        return None
    size = match.package.presentation.canvas if match.package.presentation else {}
    canvas = {name: size[name] for name in ("width", "height") if _positive(size.get(name))}
    elements = _elements(match, player, actions, materials, assets, media_types)
    return {"canvas": canvas, "elements": elements, "faces": faces, "assets": assets, **labels}


def project_seat(match: ActiveMatch, seat: ObjectRef) -> dict:
    """Project a host-authorized seat without exposing package or internal state."""
    view = seat_view(match, seat)
    ending = match.runtime.state.ending
    if ending and not ending["sealed"]:
        view.update(phase="settling", result=None)
    actions = actions_for_seat(match, seat, view)
    view["availableInvocations"] = [action.invocation() for action in actions]
    return {"phase": "result" if view["phase"] == "result" else "playing",
            "view": view, "actions": [action.public() for action in actions],
            "layout": _layout(match, seat.instanceId, view, actions)}

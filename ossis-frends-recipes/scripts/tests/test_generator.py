"""Unit tests for invariants the corpus loops cannot reach.

The corpus loops prove agreement with Frends' own output. These prove the
things that only show up on generated files: that the two representations
stay in step, that unsupported constructs are refused rather than
approximated, and that the round trip through the generator is stable.

Run: python3 -m tests.test_generator
"""

import json
import sys
from collections import Counter
import xml.etree.ElementTree as ET

from frendsgen.spec import load_spec
from frendsgen.emit import emit, process_export, template_export
from frendsgen.validate import validate_process, ERROR
from frendsgen.parse import lift_process
from frendsgen.despec import despec, to_yaml
from frendsgen.ir import SpecError

FAILURES = []


def check(cond, msg):
    if not cond:
        FAILURES.append(msg)


def refuses(doc, needle):
    try:
        proc = load_spec(doc)
        emit(proc)
    except SpecError as exc:
        check(needle in str(exc),
              f"refusal for {needle!r} did not name it: {exc}")
        return
    FAILURES.append(f"expected a refusal naming {needle!r}, got none")


MINIMAL = {"name": "T", "steps": [{"return": {"csharp": "1"}}]}

FULL = {
    "name": "Full",
    "modifier": "test@example.com",
    "variables": [{"name": "BaseUrl", "value": '"https://x"'},
                  {"name": "Token", "value": '""', "secret": True}],
    "steps": [
        {"assign": {"variable": "acc", "expression": {"csharp": "new JArray()"}}},
        {"while": {"name": "Pages", "condition": {"csharp": "#var.more"},
                   "max_iterations": 50, "do": [
                       {"task": {"type": "http_request",
                                 "params": {"method": "GET",
                                            "url": {"csharp": "#var.BaseUrl"},
                                            "authentication": "OAuth",
                                            "token": {"csharp": "#var.Token"},
                                            "headers": [{"name": "Accept",
                                                         "value": "application/json"}]}},
                        "name": "Fetch", "retry": 3},
                       {"decision": {"name": "OK?",
                                     "condition": {"csharp": "#result[Fetch].StatusCode == 200"},
                                     "else": [{"throw": {"message": "bad"}}]}},
                       {"foreach": {"name": "Each", "item": "row",
                                    "in": {"csharp": "#result[Fetch].Body"},
                                    "do": [{"code": {"variable": "acc",
                                                     "statement_mode": False,
                                                     "expression": {"csharp": "#var.acc"}},
                                            "name": "Collect"},
                                           {"return": {"csharp": "#var.row_index"}}]}},
                       {"return": {"csharp": "#var.more"}}]}},
        {"decision": {"name": "Any?", "condition": {"csharp": "true"},
                      "then": [{"code": {"expression": {"csharp": "{ }"}},
                                "name": "Side effect"}]}},
        {"return": {"csharp": "#var.acc"}},
    ],
}


def test_generated_files_validate():
    for doc in (MINIMAL, FULL):
        out = emit(load_spec(doc), seed=3)
        errs = [f for f in validate_process(out["process"]) if f.sev == ERROR]
        check(not errs, f"{doc['name']}: generated file has errors: {errs[:3]}")


def test_ids_agree_between_representations():
    """The point of the single walk: no id in one representation and not the
    other, and no id allocated twice."""
    out = emit(load_spec(FULL), seed=3)
    eps = json.loads(out["process"]["ElementParameters"])
    ep_ids = [e["Id"] for e in eps]
    check(len(ep_ids) == len(set(ep_ids)), "duplicate ElementParameters ids")

    root = ET.fromstring(out["process"]["Bpmn"])
    bpmn_ids, di_refs = set(), set()
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag in ("BPMNShape", "BPMNEdge"):
            di_refs.add(el.get("bpmnElement"))
        elif el.get("id") and tag not in ("definitions", "process", "BPMNDiagram",
                                          "BPMNPlane", "signalEventDefinition"):
            bpmn_ids.add(el.get("id"))

    shapes = {e["Id"] for e in eps}
    unnamed_flows = bpmn_ids - shapes
    check(all(i.startswith("Flow_") for i in unnamed_flows),
          f"BPMN ids without an ElementParameters entry that are not flows: "
          f"{sorted(unnamed_flows)[:5]}")
    check(shapes <= bpmn_ids, f"ElementParameters ids missing from BPMN: "
                              f"{sorted(shapes - bpmn_ids)[:5]}")
    check(not bpmn_ids - di_refs,
          f"BPMN elements with no DI: {sorted(bpmn_ids - di_refs)[:5]}")


def test_reproducible_for_a_seed():
    a = json.dumps(process_export(load_spec(FULL), seed=5)["Processes"][0]["Bpmn"])
    b = json.dumps(process_export(load_spec(FULL), seed=5)["Processes"][0]["Bpmn"])
    check(a == b, "same seed produced different ids")
    c = json.dumps(process_export(load_spec(FULL), seed=6)["Processes"][0]["Bpmn"])
    check(a != c, "different seeds produced identical ids")


def test_round_trip_through_the_generator():
    """Generated -> lift -> regenerate. Weaker than the corpus loops (the
    answer key is our own output) but it catches asymmetries between the
    emitter and the reverse parser.

    The first lift may legitimately reshape the tree without changing the
    graph: a decision whose branches never rejoin has no canonical tree, and
    the parser normalises it to "else-branch is the branch". So the shape
    invariant is checked on the graph, and byte-stability from the second
    iteration onwards."""
    first = emit(load_spec(FULL), seed=3)["process"]
    second = emit(lift_process(first), seed=3)["process"]
    third = emit(lift_process(second), seed=3)["process"]

    def hist(p):
        return sorted(Counter(e["Type"] for e in
                              json.loads(p["ElementParameters"])).items())
    check(hist(first) == hist(second),
          f"lift changed the shape histogram: {hist(first)} -> {hist(second)}")
    check(second["ElementParameters"] == third["ElementParameters"],
          "round trip is not stable at the second iteration (ElementParameters)")
    check(second["Bpmn"] == third["Bpmn"],
          "round trip is not stable at the second iteration (BPMN)")


def test_spec_can_express_everything_the_ir_holds():
    """despec is the inverse of load_spec: re-loading a despec'd IR and
    emitting it must give the same bytes. This is what makes a spec derived
    from a real export trustworthy."""
    import yaml
    first = emit(load_spec(FULL), seed=3)["process"]
    doc = despec(lift_process(first))
    reparsed = yaml.safe_load(to_yaml(doc))
    check(reparsed == doc, "spec did not survive a YAML round trip")
    second = emit(load_spec(reparsed), seed=3)["process"]
    third = emit(lift_process(second), seed=3)["process"]
    check(second["ElementParameters"] == third["ElementParameters"],
          "despec -> load -> emit is not stable")


def test_used_tasks_json_casing_follows_the_export_form():
    """Template exports uppercase the task GUID in UsedTasksJson (195/195 in
    the corpus); the tenant's own ProcessExport leaves it lowercase (1/1).
    SelectedTypeId and LinkedTasks[].Id are lowercase on both."""
    exp = process_export(load_spec(FULL), seed=3)
    p = exp["Processes"][0]
    used = json.loads(p["UsedTasksJson"])[0].split("/")[2]
    sel = [e for e in json.loads(p["ElementParameters"])
           if e["Type"] == 1][0]["SelectedTypeId"].split("/")[2]
    linked = exp["LinkedTasks"][p["UniqueIdentifier"]][0]["Id"]
    check(used.islower(), f"ProcessExport UsedTasksJson GUID not lowercase: {used}")
    check(sel.islower(), f"SelectedTypeId GUID not lowercase: {sel}")
    check(linked.islower(), f"LinkedTasks Id not lowercase: {linked}")
    check(used == sel == linked, "the three fields disagree on the GUID")
    tpl = template_export(load_spec(FULL), seed=3)["ProcessTemplates"][0]
    tused = json.loads(tpl["ProcessInfo"]["Process"]["UsedTasksJson"])[0].split("/")[2]
    check(tused.isupper(), f"Template UsedTasksJson GUID not uppercase: {tused}")


def test_retry_count_is_bounded():
    from frendsgen.ir import SpecError
    doc = {"name": "r", "steps": [{"task": {"type": "http_request",
           "params": {"url": "https://x"}}, "name": "t", "retry": 11}]}
    try:
        load_spec(doc)
        check(False, "retry: 11 was accepted")
    except SpecError:
        pass


def test_both_shape_vocabularies_agree():
    """The export side and the diagram side each carry a Type -> BPMN element
    map. They were derived separately; they must not drift."""
    from frendsgen.shapes import TYPE_TAGS, KIND_SIZE
    from frendsdiagram.shapes import TYPE_TO_SHAPE
    from frendsdiagram.generate import SHAPE
    from frendsgen.plan import DIAGRAM_SHAPE
    diagram = {}
    for (t, tag) in TYPE_TO_SHAPE:
        diagram.setdefault(t, set()).add(tag)
    for t, tags in TYPE_TAGS.items():
        if t in (3, 4, 16):                 # flows: no diagram shape entry needed
            continue
        check(diagram.get(t) == tags, f"Type {t}: export says {sorted(tags)}, "
                                      f"diagram says {sorted(diagram.get(t, []))}")
    for kind, size in KIND_SIZE.items():
        check(tuple(SHAPE[DIAGRAM_SHAPE[kind]][1]) == tuple(size),
              f"{kind}: size {size} vs diagram {SHAPE[DIAGRAM_SHAPE[kind]][1]}")


def test_task_profiles_select_the_binding():
    """A task GUID is per-installation. The binding must follow whatever the
    target's own export says, learned by PackageId from LinkedTasks."""
    from frendsgen.tasks import register_profile
    other = "0a1b2c3d-0000-4000-8000-00000000abcd"          # synthetic
    target = {"Processes": [{"UniqueIdentifier": "p",
                             "UsedTasksJson": json.dumps([f"/ProcessTask/{other}/v1"])}],
              "LinkedTasks": {"p": [{"Id": other, "PackageId": "Frends.HTTP.Request",
                                     "PackageVersion": "9.9.9"}]}}
    name = register_profile(target)
    check(name not in (None, "corpus"), "target export did not yield a profile")
    ids = {}
    for prof in ("corpus", name):
        doc = process_export(load_spec(FULL), seed=3, profile=prof)
        p = doc["Processes"][0]
        ids[prof] = json.loads(p["UsedTasksJson"])[0]
        linked = doc["LinkedTasks"][p["UniqueIdentifier"]][0]
        check(linked["Id"] in ids[prof], "LinkedTasks and UsedTasksJson disagree")
    check(ids[name].split("/")[2] == other, f"binding ignored the target: {ids}")
    check(ids["corpus"] != ids[name], f"profiles produced the same binding: {ids}")
    no_tasks = {"Processes": [{"UniqueIdentifier": "q", "UsedTasksJson": "[]"}],
                "LinkedTasks": {"q": []}}
    check(register_profile(no_tasks) is None, "empty export yielded a profile")


def test_envelopes():
    p = process_export(load_spec(FULL), seed=3)
    check(set(p) == {"Processes", "LinkedTasks", "LinkedSubProcess", "Version"},
          f"ProcessExport keys: {sorted(p)}")
    guid = p["Processes"][0]["UniqueIdentifier"]
    check(list(p["LinkedTasks"]) == [guid], "LinkedTasks is not keyed by the process GUID")
    check(p["LinkedTasks"][guid][0]["PackageId"] == "Frends.HTTP.Request",
          "LinkedTasks does not carry the HTTP Request package")
    check(p["Processes"][0]["ProcessVariablesJson"] is not None,
          "ProcessExport lost the Process Variables")

    t = template_export(load_spec(FULL), seed=3)
    tpl = t["ProcessTemplates"][0]
    check(tpl["ProcessVariablesJson"] is not None,
          "Template lost the Process Variables from the wrapper")
    check(tpl["ProcessInfo"]["Process"]["ProcessVariablesJson"] is None,
          "Template inner ProcessVariablesJson should be null, as in all 77 corpus files")
    check(tpl["ProcessInfo"]["Process"]["Modifier"] is not None,
          "Modifier must be non-null")


def test_refusals_name_the_element():
    refuses({"name": "T", "steps": [{"catch": {}}]}, "catch")
    refuses({"name": "T", "steps": [{"intermediate_return": {}}]}, "intermediate_return")
    refuses({"name": "T", "steps": [{"parallel_foreach": {}}]}, "parallel_foreach")
    refuses({"name": "T", "steps": [{"scheduled_resume": {}}]}, "scheduled_resume")
    refuses({"name": "T", "steps": [{"task": {"type": "sftp_read"}}]}, "sftp_read")
    refuses({"name": "T", "steps": [{"foreach": {"item": "a", "in": "b", "loop": 1}}]},
            "loop")
    refuses({"name": "T", "steps": [{"task": {"type": "http_request",
                                              "params": {"metod": "GET"}}}]}, "metod")
    refuses({"name": "T", "steps": [{"task": {"type": "http_request",
                                              "params": {"method": "TRACE"}}}]}, "TRACE")
    refuses({"name": "T", "nonsense": 1, "steps": []}, "nonsense")
    refuses({"name": "T", "trigger": "carrier_pigeon", "steps": []}, "carrier_pigeon")


def test_decision_with_a_merging_branch_gets_a_return_to_merge_to():
    """A decision whose else-branch merges back needs something after it.
    The loader appends a Return rather than leaving the graph open, so the
    _wire guard for a dangling merge should be unreachable from a spec."""
    out = emit(load_spec({"name": "T", "steps": [
        {"decision": {"name": "D", "condition": "true",
                      "then": [{"return": {"csharp": "1"}}]}}]}), seed=3)
    eps = json.loads(out["process"]["ElementParameters"])
    check(len([e for e in eps if e["Type"] == 5]) == 2,
          "expected the branch Return plus an appended merge Return")
    errs = [f for f in validate_process(out["process"]) if f.sev == ERROR]
    check(not errs, f"open merge produced an invalid file: {errs[:2]}")


def test_assign_variable_omits_use_statement_mode():
    """An Assign Variable carries no useStatementMode key: 135 of 138 30x30
    scriptTasks in the corpus omit it, 37 of 37 100x80 ones carry it."""
    out = emit(load_spec({"name": "T", "steps": [
        {"assign": {"variable": "x", "expression": {"csharp": "1"}}},
        {"code": {"variable": "y", "expression": {"csharp": "{ return 1; }"}},
         "name": "C"},
        {"return": {"csharp": "#var.y"}}]}), seed=3)
    eps = {e["Name"]: e for e in json.loads(out["process"]["ElementParameters"])}
    check("useStatementMode" not in eps["Assign x"]["Parameters"],
          "Assign Variable emitted useStatementMode")
    check("useStatementMode" in eps["C"]["Parameters"],
          "Code Task did not emit useStatementMode")


def test_both_branches_terminating_needs_no_successor():
    """The bug the reverse parser found: such a decision is itself terminal,
    so no Return may be appended after it."""
    out = emit(load_spec({"name": "T", "steps": [
        {"decision": {"name": "D", "condition": "true",
                      "then": [{"return": {"csharp": "1"}}],
                      "else": [{"throw": {"message": "no"}}]}}]}), seed=3)
    eps = json.loads(out["process"]["ElementParameters"])
    returns = [e for e in eps if e["Type"] == 5]
    check(len(returns) == 1, f"expected 1 Return, got {len(returns)}")


def test_gateway_default_and_flow_entries():
    out = emit(load_spec(FULL), seed=3)
    eps = {e["Id"]: e for e in json.loads(out["process"]["ElementParameters"])}
    root = ET.fromstring(out["process"]["Bpmn"])
    gateways = [el for el in root.iter() if el.tag.endswith("exclusiveGateway")]
    check(gateways, "no gateways in the full example")
    for gw in gateways:
        outs = [c.text for c in gw if c.tag.endswith("outgoing")]
        check(gw.get("default") in outs, f"{gw.get('id')}: default not among outgoing")
        marked = [f for f in outs if eps.get(f, {}).get("IsDefault")]
        check(marked == [gw.get("default")],
              f"{gw.get('id')}: IsDefault {marked} != default {gw.get('default')}")
    # a flow gets an entry iff it leaves a gateway
    gw_flows = {c.text for gw in gateways for c in gw if c.tag.endswith("outgoing")}
    flow_entries = {i for i, e in eps.items() if e["Type"] == 4}
    check(flow_entries == gw_flows,
          f"flow entries {sorted(flow_entries)} != gateway flows {sorted(gw_flows)}")


def test_retry_marker_matches_should_retry():
    out = emit(load_spec(FULL), seed=3)
    eps = {e["Id"]: e for e in json.loads(out["process"]["ElementParameters"])}
    root = ET.fromstring(out["process"]["Bpmn"])
    for el in root.iter():
        if not el.tag.endswith("}task"):
            continue
        marker = any(c.tag.endswith("standardLoopCharacteristics") for c in el)
        check(marker == bool(eps[el.get("id")]["ShouldRetry"]),
              f"{el.get('id')}: retry marker {marker} vs ShouldRetry")


def test_containers_carry_the_right_loop_element():
    out = emit(load_spec(FULL), seed=3)
    eps = {e["Id"]: e for e in json.loads(out["process"]["ElementParameters"])}
    want = {10: "multiInstanceLoopCharacteristics", 11: "standardLoopCharacteristics"}
    seen = set()
    for el in ET.fromstring(out["process"]["Bpmn"]).iter():
        if not el.tag.endswith("subProcess"):
            continue
        t = eps[el.get("id")]["Type"]
        seen.add(t)
        have = [c.tag.split("}")[-1] for c in el if "LoopCharacteristics" in c.tag]
        check(have == [want[t]], f"{el.get('id')}: Type {t} carries {have}")
        starts = [c for c in el if c.tag.endswith("startEvent")]
        check(len(starts) == 1 and eps[starts[0].get("id")]["Type"] == 13,
              f"{el.get('id')}: inner start event is wrong")
    check(seen == {10, 11}, f"full example should exercise both containers, saw {seen}")


# --- 6.3 constructs ---------------------------------------------------------

import glob
import os
import yaml
from frendsgen.tasks import task_for_type_id

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = [os.path.join(HERE, "..", "..", "assets", "fixtures", "shapes-6.3.json"),
            os.path.join(HERE, "..", "..", "assets", "fixtures", "reference-6.4.json")]
SUB = {"name": "S", "guid": "00000000-0000-4000-8000-000000000201",
       "parameters": ["input"]}


def _six(steps, **top):
    return {"name": "T", "target": "6.3", "subprocesses": [SUB], "steps": steps, **top}


def test_fixtures_are_validator_clean():
    """Calibration: the export validator reports nothing on the 6.3.2
    reference export. A rule that fires on Frends' own output is a bug in
    the rule."""
    check(os.path.exists(FIXTURES[0]), "reference export missing")
    for f in FIXTURES:
        doc = json.load(open(f, encoding="utf-8"))
        for p in doc["Processes"]:
            out = validate_process(p)
            check(not out, f"{os.path.basename(f)}: {[str(x) for x in out][:3]}")


def _lift_emit(f):
    from frendsgen.parse import lift_file
    from frendsgen.tasks import register_profile
    doc = json.load(open(f, encoding="utf-8"))
    prof = register_profile(doc) or "corpus"
    old = os.environ.get("FRENDS_TASK_OFFLINE")
    os.environ["FRENDS_TASK_OFFLINE"] = "1"    # a non-HTTP Task rebuilds from its shape
    try:
        proc = lift_file(f)[0]
        proc.unique_identifier = doc["Processes"][0]["UniqueIdentifier"]
        return doc, process_export(proc, profile=prof)
    finally:
        if old is None:
            os.environ.pop("FRENDS_TASK_OFFLINE", None)
        else:
            os.environ["FRENDS_TASK_OFFLINE"] = old


def test_fixtures_rebuild_shape_for_shape():
    """The answer key is Frends output. Lift each reference export, emit it,
    and every ElementParameters entry must come back identical by Id, except
    (a) artifacts, which the importable form does not carry, and (b) the HTTP
    Request Task, which the generator writes as the public templates have it."""
    def norm(e):
        e = dict(e)
        for k in ("Name", "Description"):
            if e[k] == "":
                e[k] = None
        return e
    for f in FIXTURES:
        doc, out = _lift_emit(f)
        a = {e["Id"]: norm(e) for e in json.loads(doc["Processes"][0]["ElementParameters"])}
        b = {e["Id"]: norm(e) for e in json.loads(out["Processes"][0]["ElementParameters"])}
        skip = {i for i, e in a.items() if e["Type"] in (22, 23)
                or (e["Type"] == 1 and task_for_type_id(e["SelectedTypeId"]) == "http_request")}
        for i in a:
            if i in skip:
                continue
            check(i in b, f"{os.path.basename(f)}: {i} (Type {a[i]['Type']}) not rebuilt")
            if i in b:
                check(a[i] == b[i], f"{os.path.basename(f)}: {i} Type {a[i]['Type']} "
                                    f"differs")
        check(not set(b) - set(a), f"{os.path.basename(f)}: extra entries "
                                   f"{sorted(set(b) - set(a))}")
        po, pg = doc["Processes"][0], out["Processes"][0]
        for k in ("TriggersJson", "ManualTriggerJson", "UsedSubprocessesJson",
                  "FrendsVersion", "ProcessExecutionVersion", "TargetFramework",
                  "PreserveReferencesAtCheckpoint", "RequiredEnvironmentVariables",
                  "StaticRequiredEnvironmentVariables", "PromotedResultVariablesJson",
                  "RequiredCertificates", "StaticRequiredCertificates"):
            check(po.get(k) == pg.get(k), f"{os.path.basename(f)}: {k} differs")
        check(doc["LinkedSubProcess"] == out["LinkedSubProcess"],
              f"{os.path.basename(f)}: LinkedSubProcess differs")
        check(not [x for x in validate_process(pg) if x.sev == ERROR],
              f"{os.path.basename(f)}: rebuilt file does not validate")


def test_fixtures_rebuild_the_same_bpmn_graph():
    """Element, event definition, parent, name and default flow of every
    node, and the source/target/name of every flow, match the original."""
    L = lambda t: t.split("}")[-1]
    skip = {"textAnnotation", "association", "group", "dataObject",
            "dataObjectReference", "dataStoreReference", "dataOutputAssociation"}

    def struct(bpmn):
        r = ET.fromstring(bpmn)
        nodes, flows = set(), []

        def walk(el, parent):
            for c in el:
                t, i = L(c.tag), c.get("id")
                if t == "sequenceFlow":
                    flows.append((c.get("sourceRef"), c.get("targetRef"),
                                  c.get("name") or None))
                elif i and t not in skip and not t.endswith(("EventDefinition",
                                                             "Characteristics")):
                    defs = tuple(L(x.tag) for x in c
                                 if L(x.tag).endswith(("EventDefinition",
                                                       "Characteristics")))
                    nodes.add((i, t, defs, parent, c.get("name") or None,
                               c.get("default")))
                    walk(c, i if t == "subProcess" else parent)
        walk(next(x for x in r if L(x.tag) == "process"), None)
        return nodes, sorted(flows)
    for f in FIXTURES:
        doc, out = _lift_emit(f)
        a = struct(doc["Processes"][0]["Bpmn"])
        b = struct(out["Processes"][0]["Bpmn"])
        check(a[0] == b[0], f"{os.path.basename(f)}: nodes differ {sorted(a[0] ^ b[0])[:3]}")
        check(a[1] == b[1], f"{os.path.basename(f)}: flows differ")


def test_fixtures_survive_the_spec_round_trip():
    """lift -> YAML spec -> load -> emit gives the same ElementParameters
    (as a multiset: regenerated ids are new)."""
    from frendsgen.parse import lift_file
    from frendsgen.tasks import register_profile
    key = lambda e: json.dumps([e["Type"], e["Parameters"], e["SelectedTypeId"],
                                e["Name"] or None, e["IsDefault"],
                                e["PromoteResultAs"]], sort_keys=True)
    os.environ["FRENDS_TASK_OFFLINE"] = "1"
    try:
        pairs = []
        for f in FIXTURES:
            prof = register_profile(json.load(open(f, encoding="utf-8"))) or "corpus"
            a = process_export(lift_file(f)[0], profile=prof)
            y = to_yaml(despec(lift_file(f)[0]))
            b = process_export(load_spec(yaml.safe_load(y)), profile=prof)
            pairs.append((f, a, b))
    finally:
        os.environ.pop("FRENDS_TASK_OFFLINE", None)
    for f, a, b in pairs:
        ca = Counter(map(key, json.loads(a["Processes"][0]["ElementParameters"])))
        cb = Counter(map(key, json.loads(b["Processes"][0]["ElementParameters"])))
        check(ca == cb, f"{os.path.basename(f)}: spec round trip lost "
                        f"{list((ca - cb).keys())[:1]}")


def test_dmn_table_rebuilds_the_reference_xml():
    """The table builder writes what the 6.3.2 editor wrote, up to the
    editor's random element ids."""
    from frendsgen.dmn import parse_dmn, build_dmn
    import re
    doc = json.load(open(FIXTURES[0], encoding="utf-8"))
    e = next(e for e in json.loads(doc["Processes"][0]["ElementParameters"])
             if e["Type"] == 21)
    t = parse_dmn(e["Parameters"]["dmnXml"], e["Parameters"]["parameters"])
    t.raw_xml = None
    xml, did, params = build_dmn(t, e["Id"])
    strip = lambda x: re.sub(r'id="(InputClause|LiteralExpression|DecisionRule|'
                             r'UnaryTests)_[a-z0-9]+"', 'id="X"', x)
    check(strip(xml) == strip(e["Parameters"]["dmnXml"]), "DMN XML differs")
    check(did == e["Parameters"]["decisionId"], "decisionId differs")
    check(params == e["Parameters"]["parameters"], "DMN parameters differ")


def test_all_shapes_example_generates_clean():
    path = os.path.join(HERE, "..", "..", "assets", "examples", "all-shapes-6.3.yaml")
    proc = load_spec(yaml.safe_load(open(path, encoding="utf-8")))
    out = process_export(proc)
    errs = [x for x in validate_process(out["Processes"][0]) if x.sev == ERROR]
    check(not errs, f"all-shapes example: {[str(x) for x in errs][:3]}")
    types = {e["Type"] for e in json.loads(out["Processes"][0]["ElementParameters"])}
    want = {0, 1, 2, 4, 5, 6, 7, 8, 12, 13, 14, 15, 16, 17, 18, 20, 21, 24, 25, 26}
    check(want <= types, f"example misses Types {sorted(want - types)}")


def test_63_refusals():
    task = {"task": {"type": "http_request", "params": {"method": "GET", "url": "x"}}}
    refuses({"name": "T", "steps": [{"scope": {"do": [{"return": "1"}]}}]}, "6.3")
    ok_handler = {"assign": {"variable": "e", "expression": "1"}}
    refuses(_six([{"foreach": {"item": "i", "in": "x", "do": [{"return": "1"}]},
                   "on_error": {"do": ok_handler}}, {"return": "1"}]), "Foreach")
    refuses(_six([{**task, "respond_early": "1",
                   "on_error": {"do": ok_handler}}, {"return": "1"}]), "not both")
    # Frends 6.3.2 run: Process Variable values are JSON, not C#
    refuses({"name": "T", "variables": [{"name": "L", "value": "new JArray()"}],
             "steps": [{"return": "1"}]}, "not JSON")
    refuses({"name": "T", "steps": [{"assign": {"variable": "short", "expression": "1"}},
                                    {"return": "1"}]}, "C# keyword")
    # Frends 6.3.2 import: CS1977, lambda on a dynamic #var
    refuses(_six([{"code": {"statement_mode": True, "variable": "v", "expression": {
        "csharp": "{ return #var.jokes.Any(x => x != null); }"}}}, {"return": "1"}]),
            "CS1977")
    # Frends 6.3.2 import: an API Trigger with no OpenAPI document is a parse error
    refuses(_six([{"return": "1"}], trigger={"type": "api", "config": {
        "routeTemplate": "api/x/y"}}), "openApiDocument")
    # Frends 6.3.2 import refused a Catch whose handler throws
    refuses(_six([{**task, "on_error": {"do": {"throw": {"message": "x"}}}}]),
            "cannot end the Process")
    # Frends 6.3.2 compile: CS8030 for a value returned from a void Code Task
    refuses(_six([{"code": {"statement_mode": True,
                            "expression": {"csharp": "{ return 1; }"}}}]), "CS8030")
    refuses(_six([{"code": {"statement_mode": True, "variable": "v",
                            "expression": {"csharp": "{ var x = 1; }"}}}]), "must")
    # Frends import: CS0826 for an implicitly typed empty array
    refuses(_six([{"assign": {"variable": "v", "expression": "new[] { }"}},
                  {"return": "1"}]), "CS0826")
    refuses(_six([{"code": {"statement_mode": True, "variable": "v", "expression": {
        "csharp": "{ var a = new [] {}; return a; }"}}}, {"return": "1"}]), "CS0826")
    refuses(_six([{"return": {"text": "{{ new[]{ } }}"}}]), "CS0826")
    load_spec(_six([{"assign": {"variable": "v", "expression": "new[] { 1, 2 }"}},
                    {"return": "1"}]))
    load_spec(_six([{"assign": {"variable": "v", "expression": "new string[] { }"}},
                    {"return": "1"}]))
    # Frends import: "All branches of decision node must join" for a
    # Checkpoint loop off the main path
    wait = {"wait_until": {"checkpoint": {"name": "W", "ttl_minutes": 60},
                           "condition": "true", "every_minutes": 5,
                           "max_iterations": 3}}
    refuses(_six([{"decision": {"name": "D", "condition": "true",
                                "then": [wait], "else": []}},
                  {"return": "1"}]), "wait_until cannot sit inside")
    refuses(_six([{"scope": {"name": "S", "do": [wait]}}, {"return": "1"}]),
            "wait_until cannot sit inside")
    refuses(_six([{"foreach": {"name": "F", "in": "#var.x", "item": "i",
                               "do": [wait]}}, {"return": "1"}]),
            "wait_until cannot sit inside")
    load_spec(_six([wait, {"return": "1"}]))
    # Run time: a repeating Schedule with no delay divides by zero
    refuses(_six([{"return": "1"}], trigger={"type": "schedule", "config": {
        "recurring": True, "repeatDelay": 15}}), "repeatDelaySeconds")
    load_spec(_six([{"return": "1"}], trigger={"type": "schedule", "config": {
        "recurring": True, "repeatDelay": 15, "repeatDelaySeconds": 900}}))
    load_spec(_six([{"return": "1"}], trigger="schedule"))
    refuses(_six([{**task, "on_error": {"do": [{"return": "1"}, {"return": "2"}]}}]),
            "exactly one shape")
    refuses(_six([{"call": {"subprocess": "Nope"}}]), "not bound")
    refuses(_six([{"call": {"subprocess": "S", "params": {"inptu": "x"}}}]), "inptu")
    refuses(_six([{"dmn": {"inputs": [{"expression": "#var.x"}], "rules": []}}]), "'#'")
    refuses(_six([{"shared_state": {"operation": "TryRemove", "key": "k"}}]), "TryRemove")
    refuses(_six([{"ai_connector": {}}]), "params")
    refuses(_six([{"return": "1"}], trigger={"type": "service_bus", "config": {
        "connectionString": "Endpoint=sb://x;SharedAccessKey=abc"}}), "credential")
    refuses(_six([{"return": "1"}], trigger={"type": "http", "config": {
        "routeTemplate": "/a/{{#var.x}}"}}), "plain text")
    refuses(_six([{"return": "1"}], trigger={"type": "file", "config": {"bogus": 1}}),
            "bogus")
    refuses(_six([{**task, "on_error": {"do": {"decision": {"condition": "true"}}}}]),
            "cannot be the Catch handler")
    refuses(_six([{"return": "1"}], trigger={"type": "conditional", "config": {
        "processGuid": "00000000-0000-4000-8000-000000000201"}}), "per-Tenant")
    refuses(_six([{"return": "1"}], trigger={"type": "conditional",
                                            "subprocess": "Nope"}), "not bound")
    refuses(_six([{"inclusive": {"branches": [{"name": "A", "condition": "true"},
                                              {"name": "A", "condition": "false"}]}}]),
            "unique")


def test_catch_rejoins_and_loop_closes():
    out = emit(load_spec(_six([
        {"task": {"type": "http_request", "params": {"method": "GET", "url": "x"}},
         "name": "Get", "on_error": {"do": {"assign": {"variable": "v",
                                                       "expression": "1"}}}},
        {"wait_until": {"condition": "true", "every_minutes": 5, "max_iterations": 3}},
        {"return": "1"}])))
    eps = {e["Id"]: e for e in json.loads(out["process"]["ElementParameters"])}
    plan = out["plan"]
    catch = next(n for n in plan.nodes if n.kind == "catch")
    get = next(n for n in plan.nodes if n.name == "Get")
    handler = catch.handler
    after = [f.tgt for f in plan.flows if f.src is get and f.tgt is not catch]
    back = [f.tgt for f in plan.flows if f.src is handler]
    check(after == back, "Catch handler does not rejoin at the guarded shape's successor")
    resume = next(n for n in plan.nodes if n.kind == "scheduled_resume")
    cp = next(n for n in plan.nodes if n.kind == "checkpoint")
    check([f.tgt for f in plan.flows if f.src is resume] == [cp],
          "Scheduled Resume does not loop back to its Checkpoint")
    check(eps[resume.bid]["Type"] == 25 and eps[cp.bid]["Type"] == 24,
          "long-running Types are wrong")
    check(not [x for x in validate_process(out["process"]) if x.sev == ERROR],
          "catch/loop file does not validate")


def test_caller_binds_to_a_generated_subprocess():
    from frendsgen.spec import subprocess_refs_from_export
    sub = process_export(load_spec({
        "name": "Sub", "target": "6.3", "subprocess": True,
        "unique_identifier": "00000000-0000-4000-8000-000000000555",
        "trigger": {"type": "manual", "parameters": [{"name": "count", "default": "3"}]},
        "steps": [{"return": "#trigger.data.count"}]}))
    check(sub["Processes"][0]["IsSubprocess"] is True, "IsSubprocess not set")
    refs = subprocess_refs_from_export(sub)
    check(refs.get("Sub") and refs["Sub"].guid == "00000000-0000-4000-8000-000000000555"
          and refs["Sub"].parameters == ["count"], f"binding wrong: {refs}")
    # Frends 6.3.2: a trimmed copy failed import ("can't find subprocess")
    check(refs["Sub"].manual_triggers_json == sub["Processes"][0]["ManualTriggerJson"],
          "LinkedSubProcess ManualTriggersJson is not the Subprocess's own, verbatim")
    caller = load_spec({"name": "C", "target": "6.3",
                        "steps": [{"call": {"subprocess": "Sub", "params": {"count": "2"}}},
                                  {"return": "1"}]})
    caller.subprocesses.update(refs)
    out = process_export(caller)
    p = out["Processes"][0]
    check("00000000-0000-4000-8000-000000000555" in json.loads(p["UsedSubprocessesJson"]),
          "caller does not list the Subprocess")
    check(not [x for x in validate_process(p) if x.sev == ERROR], "caller does not validate")
    refuses({"name": "S", "target": "6.3", "subprocess": True,
             "triggers": ["manual", "schedule"], "steps": [{"return": "1"}]}, "exactly one Trigger")


def test_skill_frontmatter_matches_the_pinned_description():
    """An unquoted description is cut at ` #env` (a YAML comment). Parse the
    frontmatter and compare with the text pinned in build/README.md."""
    import re
    root = os.path.join(HERE, "..", "..")
    skill = open(os.path.join(root, "SKILL.md"), encoding="utf-8").read()
    fm = yaml.safe_load(skill.split("---")[1])
    pinned = re.search(r"> (Expert knowledge for the Frends iPaaS.*?)\n",
                       open(os.path.join(root, "build", "README.md"),
                            encoding="utf-8").read()).group(1)
    check(fm["description"] == pinned, "SKILL.md description differs from the "
                                       "pinned one (unquoted '#'?)")
    check(len(fm["description"]) <= 1024, "description longer than 1024 characters")



def test_generate_lists_env_references():
    """RequiredEnvironmentVariables stays empty, so the #env references a
    Process needs are printed after generate instead."""
    import contextlib, io, tempfile
    from frendsgen.cli import main as cli_main
    spec = {"name": "EnvList", "target": "6.3", "steps": [
        {"assign": {"variable": "u", "expression": "#env.Api.BaseUrl"}},
        {"return": "#env.Api.BaseUrl + #env.Api.Path"}]}
    with tempfile.TemporaryDirectory() as d:
        src, out = os.path.join(d, "s.json"), os.path.join(d, "o.json")
        json.dump(spec, open(src, "w"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["generate", src, "-o", out])
    text = buf.getvalue()
    check(rc == 0, f"generate failed: {text}")
    check("Api.BaseUrl, Api.Path" in text and "refuses the deploy" in text,
          f"env references not listed once each: {text}")


def test_shape_names_are_unique():
    """Frends refuses an import with two shapes of the same name."""
    a = lambda n, v: {"assign": {"name": n, "variable": v, "expression": "1"}}
    refuses(_six([a("Same", "x"), a("Same", "y"), {"return": "1"}]),
            "already used")
    refuses(_six([a("Same", "x"),
                  {"decision": {"name": "D", "condition": "true",
                                "then": [a("Same", "y")], "else": []}},
                  {"return": "1"}]), "already used")
    refuses(_six([{"scope": {"name": "Same", "do": [a("Same", "y")]}},
                  {"return": "1"}]), "already used")
    load_spec(_six([a("One", "x"), a("Two", "y"), {"return": "1"}]))
    # unnamed shapes are not compared
    load_spec(_six([{"assign": {"variable": "x", "expression": "1"}},
                    {"assign": {"variable": "x", "expression": "2"}},
                    {"return": "1"}]))


def test_result_of_a_branch_shape_after_the_join():
    """#result[X] after the join, where X ran in one branch only, fails to
    compile with CS0165."""
    code = lambda n: {"code": {"name": n, "variable": "v",
                               "expression": "{ return 1; }"}}
    refuses(_six([{"decision": {"name": "D", "condition": "true",
                                "then": [code("C")], "else": []}},
                  {"return": "#result[C]"}]), "CS0165")
    refuses(_six([{"decision": {"name": "D", "condition": "true",
                                "then": [{"scope": {"name": "S",
                                                    "do": [code("C")]}}],
                                "else": []}},
                  {"assign": {"variable": "w", "expression": "#result[C]"}},
                  {"return": "1"}]), "CS0165")
    refuses(_six([{"inclusive": {"name": "I", "branches": [
                      {"name": "a", "condition": "true", "do": [code("C")]}]}},
                  {"return": "#result[C]"}]), "CS0165")
    refuses(_six([{"scope": {"name": "Outer", "do": [
                      {"decision": {"name": "D", "condition": "true",
                                    "then": [code("C")], "else": []}}]}},
                  {"return": "#result[C]"}]), "CS0165")
    # the other branch ends the Process, so there is no join: allowed
    load_spec(_six([{"decision": {"name": "D", "condition": "true",
                                  "then": [code("C")],
                                  "else": [{"throw": {"message": "no"}}]}},
                    {"return": "#result[C]"}]))
    # inside the same branch: allowed
    load_spec(_six([{"decision": {"name": "D", "condition": "true",
                                  "then": [code("C"), {"return": "#result[C]"}],
                                  "else": []}},
                    {"return": "1"}]))
    # a shape before the decision: allowed
    load_spec(_six([code("C"),
                    {"decision": {"name": "D", "condition": "true",
                                  "then": [{"assign": {"variable": "z",
                                                       "expression": "1"}}],
                                  "else": []}},
                    {"return": "#result[C]"}]))



def _task_repo(d):
    """A local git repo with one Task, Party.Demo.Run, at versions 1.0.0 and
    1.1.0 (1.1.0 adds Options.Retries)."""
    import subprocess
    proj = os.path.join(d, "Party.Demo.Run", "Party.Demo.Run")
    os.makedirs(os.path.join(proj, "Definitions"))
    def w(rel, text):
        open(os.path.join(proj, rel), "w").write(text)
    def git(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com"] + list(a),
                       cwd=d, check=True, capture_output=True)
    w("FrendsTaskMetadata.json", '{"Tasks":[{"TaskMethod":"Party.Demo.Run.Demo.Run"}]}')
    w("Run.cs", """namespace Party.Demo.Run;
public static class Demo
{
    /// <summary>x</summary>
    public static Result Run([PropertyTab] Input input, [PropertyTab] Options options, CancellationToken cancellationToken)
    { return null; }
}""")
    w("Definitions/Input.cs", """namespace Party.Demo.Run.Definitions;
public class Input
{
    /// <summary>Where.</summary>
    [DefaultValue("/in")]
    [DisplayFormat(DataFormatString = "Text")]
    public string Path { get; set; }
    [DisplayFormat(DataFormatString = "Sql")]
    public string Query { get; set; }
    [DefaultValue(Mode.Fast)]
    public Mode Mode { get; set; }
    public Pair[] Pairs { get; set; } = Array.Empty<Pair>();
    public byte[] Bytes { get; set; }
}
public enum Mode { Slow, Fast }
public class Pair
{
    [DisplayFormat(DataFormatString = "Text")]
    public string Name { get; set; }
    public object Value { get; set; }
}""")
    w("Definitions/Options.cs", """namespace Party.Demo.Run.Definitions;
public class Options
{
    [DefaultValue(true)]
    public bool ThrowErrorOnFailure { get; set; } = true;
}""")
    w("Party.Demo.Run.csproj", "<Project><PropertyGroup><Version>1.0.0</Version></PropertyGroup></Project>")
    git("init", "-q"); git("add", "-A"); git("commit", "-q", "-m", "1.0.0")
    w("Definitions/Options.cs", """namespace Party.Demo.Run.Definitions;
public class Options
{
    [DefaultValue(true)]
    public bool ThrowErrorOnFailure { get; set; } = true;
    [DefaultValue(3)]
    public int Retries { get; set; }
}""")
    w("Party.Demo.Run.csproj", "<Project><PropertyGroup><Version>1.1.0</Version></PropertyGroup></Project>")
    git("add", "-A"); git("commit", "-q", "-m", "1.1.0")


def _tenant_export(version, shape=None):
    guid = "0a0b0c0d-0000-4000-8000-00000000abcd"
    proc = {"UniqueIdentifier": "p1", "UsedTasksJson": json.dumps([f"/ProcessTask/{guid.upper()}/v2"]),
            "ElementParameters": json.dumps(
                [{"Id": "A", "Type": 1, "SelectedTypeId": f"/ProcessTask/{guid}/v2",
                  "Parameters": shape}] if shape else [])}
    return {"Processes": [proc], "LinkedTasks": {"p1": [{
        "Id": guid, "PackageId": "Party.Demo.Run", "PackageVersion": version,
        "Name": "Party.Demo.Run.Demo.Run(Input, Options, CancellationToken)",
        "FrameworkIdentifier": ".NETCoreApp"}]}}


def test_any_task_is_read_live_from_its_source():
    """A non-HTTP Task: GUID and LinkedTasks entry from the target's export,
    parameters from the Task's C# source at the export's version."""
    import tempfile
    from frendsgen import tasks
    from frendsgen.tasks import register_profile, NOTES
    with tempfile.TemporaryDirectory() as d:
        os.environ["FRENDS_TASK_OFFLINE"] = "1"
        try:
            _task_repo(d)
            step = {"task": {"type": "Party.Demo.Run", "source": d, "params": {
                "input": {"Query": "SELECT 1", "Pairs": [{"Name": "a", "Value": {"csharp": "#var.x"}}]}}},
                    "name": "Run demo"}
            # no binding: refused by name, pointing at --tasks-from
            refuses(_six([step, {"return": "1"}]), "--tasks-from")
            prof = register_profile(_tenant_export("1.0.0"))
            out = emit(load_spec(_six([step, {"return": "1"}])), profile=prof)
            ep = [e for e in json.loads(out["process"]["ElementParameters"]) if e["Type"] == 1][0]
            P = ep["Parameters"]
            check(list(P) == ["input", "options", "cancellationToken"], f"groups: {list(P)}")
            check(P["input"]["Path"] == {"mode": "text", "value": "/in"}, f"Path: {P['input']['Path']}")
            check(P["input"]["Query"] == {"mode": "sql", "value": "SELECT 1"}, f"Query: {P['input']['Query']}")
            check(P["input"]["Mode"] == {"mode": "select", "value": "Fast"}, f"Mode: {P['input']['Mode']}")
            check(P["input"]["Bytes"]["mode"] == "csharp", "byte[] is an expression cell")
            check(P["input"]["Pairs"] == [{"Name": {"mode": "text", "value": "a"},
                                           "Value": {"mode": "csharp", "value": "#var.x"}}], f"Pairs: {P['input']['Pairs']}")
            check(P["options"] == {"ThrowErrorOnFailure": {"mode": "toggle", "value": True}},
                  f"1.0.0 options read at that version: {P['options']}")
            check(P["cancellationToken"] is None, "cancellationToken")
            check(ep["SelectedTypeId"] == "/ProcessTask/0a0b0c0d-0000-4000-8000-00000000abcd/v2", ep["SelectedTypeId"])
            check(out["linked_tasks"][0]["Name"].startswith("Party.Demo.Run.Demo.Run("), "LinkedTasks entry repeated")
            # at 1.1.0 the new option appears
            prof2 = register_profile(_tenant_export("1.1.0"))
            out2 = emit(load_spec(_six([step, {"return": "1"}])), profile=prof2)
            P2 = [e for e in json.loads(out2["process"]["ElementParameters"]) if e["Type"] == 1][0]["Parameters"]
            check(P2["options"].get("Retries") == {"mode": "integer", "value": 3}, f"1.1.0: {P2['options']}")
            # a select value outside the enum, an unknown field
            for params, needle in (({"input": {"Mode": "Medium"}}, "not one of"),
                                   ({"input": {"Nope": "x"}}, "unknown field")):
                bad = dict(step, task=dict(step["task"], params=params))
                try:
                    emit(load_spec(_six([bad, {"return": "1"}])), profile=prof)
                    FAILURES.append(f"expected a refusal naming {needle!r}")
                except SpecError as exc:
                    check(needle in str(exc), f"refusal did not name {needle!r}: {exc}")
            # a shape of the Task in the export fixes the key set
            shape = {"input": {"Path": {"mode": "text", "value": "/other"}},
                     "options": {"ThrowErrorOnFailure": {"mode": "toggle", "value": False}},
                     "cancellationToken": None}
            prof3 = register_profile(_tenant_export("1.0.0", shape))
            tasks._DESCRIBED.clear()
            out3 = emit(load_spec(_six([dict(step, task={"type": "Party.Demo.Run", "source": d}),
                                        {"return": "1"}])), profile=prof3)
            P3 = [e for e in json.loads(out3["process"]["ElementParameters"]) if e["Type"] == 1][0]["Parameters"]
            check(list(P3["input"]) == ["Path"], f"export key set wins: {list(P3['input'])}")
            check(P3["input"]["Path"]["value"] == "/in", "defaults still come from the source")
            check(any("differ" in n for n in NOTES), "difference between source and export noted")
        finally:
            os.environ.pop("FRENDS_TASK_OFFLINE", None)
            tasks._DESCRIBED.clear()



def test_lift_refuses_what_it_cannot_represent():
    """Parallel branches and merges across decisions are refused by name,
    never dropped or duplicated."""
    import re
    from frendsgen.parse import lift_process, Unliftable
    a = lambda n: {"assign": {"variable": n.lower(), "expression": "1"}, "name": n}

    def refused(proc, needle):
        try:
            lift_process(proc)
            FAILURES.append(f"lift accepted a Process with {needle}")
        except Unliftable as exc:
            check(needle in str(exc), f"lift refusal did not say {needle!r}: {exc}")

    def second_flow(src_id, dst_id):
        def edit(b):
            flow = (f'<bpmn2:sequenceFlow id="Flow_extra" sourceRef="{src_id}" '
                    f'targetRef="{dst_id}" />')
            return b.replace("</bpmn2:process>", flow + "</bpmn2:process>")
        return edit

    # an inner start event with two flows: a parallel split inside a Foreach
    out = emit(load_spec({"name": "W", "steps": [{"foreach": {
        "name": "F", "in": "#var.x", "item": "i", "do": [a("A"), a("B")]}}]}))
    eps = json.loads(out["process"]["ElementParameters"])
    start = [e["Id"] for e in eps if e["Type"] == 13][0]
    b_id = [e["Id"] for e in eps if e["Name"] == "B"][0]
    refused(dict(out["process"], Bpmn=second_flow(start, b_id)(out["process"]["Bpmn"])),
            "parallel branches")
    # a Trigger with two flows
    out2 = emit(load_spec({"name": "W", "steps": [a("A"), a("B")]}))
    eps2 = json.loads(out2["process"]["ElementParameters"])
    trig2 = [e["Id"] for e in eps2 if e["Type"] == 0][0]
    b2 = [e["Id"] for e in eps2 if e["Name"] == "B"][0]
    refused(dict(out2["process"], Bpmn=second_flow(trig2, b2)(out2["process"]["Bpmn"])),
            "parallel branches")
    # a branch of an inner decision that jumps into the other decision's branch
    steps = [{"decision": {"name": "D1", "condition": "true",
                           "then": [{"decision": {"name": "D2", "condition": "true",
                                                  "then": [a("X"), {"return": "1"}],
                                                  "else": [a("Y"), {"return": "2"}]}}],
                           "else": [a("Z"), {"return": "3"}]}}]
    out3 = emit(load_spec({"name": "W", "steps": steps}))
    eps3 = {e["Name"]: e["Id"] for e in json.loads(out3["process"]["ElementParameters"]) if e["Name"]}
    bp = out3["process"]["Bpmn"]
    # Y's flow now goes to Z, the outer else-branch's shape
    m = re.search(r'(<bpmn2:sequenceFlow [^>]*sourceRef="%s"[^>]*targetRef=")([^"]+)(")' % eps3["Y"], bp)
    bp = bp[:m.start(2)] + eps3["Z"] + bp[m.end(2):]
    refused(dict(out3["process"], Bpmn=bp), "reached from two branches")
    # the unedited Processes still lift
    lift_process(out["process"]); lift_process(out2["process"]); lift_process(out3["process"])


def test_shared_state_read_and_legacy_target():
    """TryGetValue as a public 5.7 template writes it; Shared State in the
    legacy form, whose element is the same as 6.3.2's."""
    out = emit(load_spec({"name": "S", "steps": [
        {"shared_state": {"operation": "TryGetValue", "key": "previousSyncTime",
                          "global": True}, "name": "Read"},
        {"shared_state": {"key": "k", "value": "1", "ttl": "24", "ttl_multiplier": 3600},
         "name": "Write"},
        {"return": "#result[Read]"}]}))
    eps = {e["Name"]: e for e in json.loads(out["process"]["ElementParameters"]) if e["Type"] == 20}
    r = eps["Read"]
    check(r["SelectedTypeId"] == "TryGetValue", r["SelectedTypeId"])
    check(r["Parameters"] == {"keyExpression": {"mode": "text", "value": "previousSyncTime"},
                              "valueExpression": {"mode": "csharp", "value": ""},
                              "ttlValue": {"mode": "integer", "value": 60},
                              "ttlMultiplier": 60, "throwIfFalse": False,
                              "isGlobalScope": True}, f"TryGetValue: {r['Parameters']}")
    check(eps["Write"]["Parameters"]["ttlValue"] == {"mode": "integer", "value": "24"},
          f"ttl kept as written: {eps['Write']['Parameters']['ttlValue']}")
    refuses({"name": "S", "steps": [{"shared_state": {"operation": "TryGetValue",
                                                      "key": "k", "value": "1"}}]},
            "takes no `value`")
    refuses({"name": "S", "steps": [{"shared_state": {"operation": "TryRemove", "key": "k"}}]},
            "TryRemove")



def test_tenant_export_items_6_4():
    """Formats from a 6.4.0 export: RequiredEnvironmentVariables, promoted
    values, TryAdd, the 6.4 envelope; #cert refused; AI model defaults."""
    def proc(steps, **top):
        doc = {"name": "R", "target": "6.4", "subprocesses": [SUB], "steps": steps}
        doc.update(top)
        return emit(load_spec(doc))["process"]
    steps = [{"assign": {"variable": "a", "expression": '#env.Dyn["k"]'}, "name": "A",
              "promote": "first"},
             {"code": {"variable": "b", "expression": {"csharp": "{ return #env.G.n; }"},
                       "statement_mode": True}, "name": "B", "promote": "second"},
             {"call": {"subprocess": "S", "params": {"input": {"csharp": "#env.G.n"}}},
              "name": "C", "promote": "third"},
             {"shared_state": {"operation": "TryAdd", "key": "key", "value": "77", "ttl": 60},
              "name": "Add"},
             {"return": "1"}]
    p = proc(steps)
    check(p["RequiredEnvironmentVariables"] == ["Dyn", "G.n"], p["RequiredEnvironmentVariables"])
    check(p["StaticRequiredEnvironmentVariables"] == ["Dyn", "G.n"], "static list")
    check(p["PromotedResultVariablesJson"] == '["first","second","third"]',
          p["PromotedResultVariablesJson"])
    eps = {e["Name"]: e for e in json.loads(p["ElementParameters"])}
    check(eps["A"]["PromoteResultAs"] == "first" and eps["C"]["PromoteResultAs"] == "third",
          "PromoteResultAs on the shapes")
    check(eps["Add"]["SelectedTypeId"] == "TryAdd" and
          eps["Add"]["Parameters"]["ttlValue"] == {"mode": "integer", "value": 60}, "TryAdd")
    check((p["FrendsVersion"], p["ProcessExecutionVersion"], p["TargetFramework"]) ==
          ("6.4.0.1164", "6.4.8", "net10.0"), "6.4 envelope")
    check(p["RequiredCertificates"] == [] and p["StaticRequiredCertificates"] == [],
          "6.4 certificate lists")
    p = proc(steps, required_env="none")
    check(p["RequiredEnvironmentVariables"] == [], "required_env: none leaves it empty")
    check("RequiredCertificates" not in emit(load_spec(_six([{"return": "1"}])))["process"],
          "6.3 has no certificate lists")
    refuses({"name": "R", "steps": [{"assign": {"variable": "a", "expression": "1"},
                                     "promote": "x"}, {"return": "1"}]}, "6.3 or 6.4 target")
    refuses(_six([{"decision": {"condition": "true", "then": [], "else": []},
                   "promote": "x"}, {"return": "1"}]), "promote")
    refuses(_six([{"assign": {"variable": "a", "expression": "#cert.partner.thumbprint"}},
                  {"return": "1"}]), "#cert")
    refuses(_six([{"return": "1"}], required_env="sometimes"), "required_env")
    ai = load_spec(_six([{"ai_connector": {"params": {"useNativeAiMode": {"mode": "toggle", "value": True}},
                                           "user_prompt": "hi"}}, {"return": "1"}]))
    model = [n for n in ai.body if n.kind == "ai_connector"][0].params["modelName"]
    check(model == "00000000-0000-0000-0000-000000000000", f"default model {model}")


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        n = len(FAILURES)
        try:
            t()
        except Exception as exc:
            FAILURES.append(f"{t.__name__} raised {type(exc).__name__}: {exc}")
        status = "ok  " if len(FAILURES) == n else "FAIL"
        print(f"  {status} {t.__name__}")
    print(f"\n{len(tests)} tests, {len(FAILURES)} failure(s)")
    for f in FAILURES:
        print("   ", f)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

"""Regression checks for the sanitized Synology News Service workflow export."""
import json
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / "docs/automation/n8n/news-service-collector.json"


def workflow():
    return json.loads(WORKFLOW.read_text(encoding="utf-8-sig"))


def node(name):
    return next(item for item in workflow()["nodes"] if item["name"] == name)


def run_node_js(name, code, inputs):
    executable = shutil.which("node")
    if not executable:
        raise RuntimeError("Node.js is required to exercise the exported n8n Code nodes")
    harness = r"""
const vm=require('node:vm');
const fixtures=JSON.parse(process.argv[1]);
const refs=fixtures.refs||{};
if (fixtures.candidate) refs['Prepare Discord Candidates']={
 itemMatching:()=>({json:fixtures.candidate}), all:()=>[{json:fixtures.candidate}]
};
const $=name=>refs[name];
const $input={all:()=>fixtures.input||[],first:()=>fixtures.input?.[0]};
const $execution={mode:fixtures.mode||'manual'};
const $json=fixtures.output||{};
const $itemIndex=0;
const outputs=vm.runInNewContext('(function(){'+fixtures.code+'\n})()',
  { $, $input, $execution, $json, $itemIndex, Date, Map, Set, Number, String, Math, JSON });
process.stdout.write(JSON.stringify(outputs));
"""
    fixture = {"code": code, **inputs}
    result = subprocess.run(
        [executable, "-e", harness, json.dumps(fixture)],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return json.loads(result.stdout)


def test_export_keeps_schedule_and_active_table_schema():
    data = workflow()
    assert data["id"] == "VP0Bro3F98I523YD"
    assert data["settings"]["saveDataSuccessExecution"] == "all"
    assert data["settings"]["saveDataErrorExecution"] == "all"
    assert data["settings"]["saveManualExecutions"] is True
    exported = json.dumps(data)
    assert "discord.com/api/webhooks" not in exported
    assert "webhookUri" not in exported
    trigger = node("Schedule Trigger")
    assert trigger["parameters"]["rule"]["interval"] == [
        {"field": "minutes", "minutesInterval": 1}
    ]
    upsert = node("Upsert row(s)")["parameters"]["columns"]
    assert upsert["mappingMode"] == "defineBelow"
    assert set(upsert["value"]) == {"video_id", "source_id", "title", "published_at", "summary"}
    assert node("Prepare Active Publication Window")
    assert node("Persist Publication Deduplication")
    assert node("Prune Retired Publications")["parameters"]["operation"] == "deleteRows"
    assert "Post Discord Card" not in {item["name"] for item in workflow()["nodes"]}
    assert "Switch" not in {item["name"] for item in workflow()["nodes"]}
    assert "Code in JavaScript4" not in {item["name"] for item in workflow()["nodes"]}
    connections = workflow()["connections"]
    load_registry = node("Load Following Registry")
    assert load_registry["parameters"]["operation"] == "readRegistry"
    assert connections["Persist Stage 4 Activation"]["main"][0][0]["node"] == "Load Following Registry"
    assert connections["Load Following Registry"]["main"][0][0]["node"] == "Merge Registry and Round Robin State"
    assert connections["Get row(s)"]["main"][0][0]["node"] == "Merge Registry and Round Robin State"
    assert connections["Merge Registry and Round Robin State"]["main"][0][0]["node"] == "Code in JavaScript3"
    selector = node("Code in JavaScript3")["parameters"]["jsCode"]
    assert "last_source_id" in selector and "$('Load Following Registry')" in selector
    assert "$('Get row(s)')" in selector
    assert connections["Code in JavaScript3"]["main"][0][0]["node"] == "Persist Round Robin Cursor"
    cursor = node("Persist Round Robin Cursor")["parameters"]
    assert cursor["operation"] == "upsert"
    assert cursor["dataTableId"]["value"] == "1pwK3p2P9Gdqo1Ek"
    assert cursor["columns"]["value"]["source_id"] == "__round_robin__"
    assert connections["Persist Round Robin Cursor"]["main"][0][0]["node"] == "Code in JavaScript"
    sender = node("Ariadne Discord Webhook")
    assert sender["type"] == "n8n-nodes-ariadne-discord.ariadneDiscordWebhook"
    assert sender["parameters"]["operation"] == "send"
    assert "credentials" not in sender
    assert connections["Mark Delivery Inflight"]["main"][0][0]["node"] == "Ariadne Discord Webhook"
    assert connections["Ariadne Discord Webhook"]["main"][0][0]["node"] == "Build Delivery Receipt"
    assert connections["Build Delivery Receipt"]["main"][0][0]["node"] == "Persist Delivery Receipt"
    assert node("RSS Read")["retryOnFail"] is True
    assert node("RSS Read")["maxTries"] == 2
    assert connections["RSS Read"]["main"][0][1]["node"] == "Prepare Fallback Tasks"
    assert connections["Prepare Fallback Tasks"]["main"][0][0]["node"] == "HTTP Request - Channel Page"
    assert connections["HTTP Request - Channel Page"]["main"][0][0]["node"] == "Parse Fallback Video IDs"
    assert connections["Parse Fallback Video IDs"]["main"][0][0]["node"] == "HTTP Request - Video Page"
    assert connections["HTTP Request - Video Page"]["main"][0][0]["node"] == "Parse Fallback Publications"
    assert connections["Parse Fallback Publications"]["main"][0][0]["node"] == "Merge Collected Publications"
    assert connections["Merge Collected Publications"]["main"][0][1]["node"] == "Prepare Discord Candidates"
    assert "$('Merge Collected Publications')" in node("Prepare Discord Candidates")["parameters"]["jsCode"]
    assert "fallback_status:'recovered'" in node("Parse Fallback Publications")["parameters"]["jsCode"]
    assert "fallback_status:'failed'" in node("Parse Fallback Video IDs")["parameters"]["jsCode"]
    assert "fallback_recovered_count" in node("Build Feed Diagnostics")["parameters"]["jsCode"]
    assert "usable===0?'failed':rssBad?'degraded':'ok'" in node("Build Feed Diagnostics")["parameters"]["jsCode"]
    assert connections["Parse Fallback Publications"]["main"][0][1]["node"] == "Build Feed Diagnostics"
    assert connections["Build Feed Diagnostics"]["main"][0][0]["node"] == "Persist Feed Diagnostics"
    assert connections["Prepare Discord Candidates"]["main"][0][0]["node"] == "Route Candidate Diagnostics"
    assert connections["Route Candidate Diagnostics"]["main"][0][0]["node"] == "Production Delivery Guard"
    assert connections["Route Candidate Diagnostics"]["main"][1][0]["node"] == "Persist Candidate Diagnostics"
    sync_header = node("HTTP Request1")["parameters"]["headerParameters"]["parameters"][0]
    assert sync_header["name"] == "X-Ariadne-Dry-Run"
    assert sync_header["value"] == "=  {{$execution.mode !== 'production' ? 'true' : 'false'}}"
    assert node("HTTP Request1")["onError"] == "continueRegularOutput"


def test_round_robin_uses_live_config_and_persists_by_last_source_id():
    code = node("Code in JavaScript3")["parameters"]["jsCode"]
    sources = [
        {"id": "UC" + letter * 22, "name": letter, "destination": "news", "enabled": True,
         "video_id": "Previous001", "published_at": "2026-11-01T00:00:00Z",
         "discord_channel_id": "123456789012345678"}
        for letter in "ABC"
    ]
    sources.append({**sources[2], "id": "UC" + "D" * 22, "enabled": False})
    registry = {"version": 1, "stage3_activated_at": "2026-11-01T00:00:00Z", "sources": sources}
    harness = r"""
const vm=require('node:vm');const f=JSON.parse(process.argv[1]);
const refs={
 'Load Following Registry':{first:()=>({json:f.registry})},
 'Get row(s)':{all:()=>f.rows.map(json=>({json}))}
};const $=name=>refs[name];
const result=vm.runInNewContext('(function(){'+f.code+'\n})()',{$,Date,Map,String,Number,Array});
process.stdout.write(JSON.stringify(result));
"""
    rows = [{"source_id": "__registry__", "state_json": "{}"},
            {"source_id": "__round_robin__", "state_json": json.dumps({"last_source_id": sources[0]["id"]})}]
    result = subprocess.run(
        [shutil.which("node"), "-e", harness, json.dumps({"code": code, "registry": registry, "rows": rows})],
        check=True, capture_output=True, text=True, timeout=10,
    )
    selected = json.loads(result.stdout)[0]["json"]
    assert selected["source_id"] == sources[1]["id"]
    state = json.loads(selected["rr_state_json"])
    assert state["last_source_id"] == sources[1]["id"]
    assert state["next_index"] == 2
    assert selected["stage3_activated_at"] == registry["stage3_activated_at"]


def test_candidate_gate_excludes_activation_history_disabled_and_prior_delivery():
    code = node("Prepare Discord Candidates")["parameters"]["jsCode"]
    activation = "2027-01-15T00:00:00.000Z"
    stage3 = "2027-01-01T00:00:00.000Z"
    checkpoint = "2027-01-14T00:00:00.000Z"

    def item(video_id, timestamp, **extra):
        return {
            "source_id": "UC" + "A" * 22,
            "video_id": video_id,
            "title": "Card " + video_id,
            "published_at": timestamp,
            "creator": "Channel",
            "destination": "news",
            "discord_channel_id": "123456789012345678",
            "enabled": True,
            "stage3_activated_at": stage3,
            "checkpoint_published_at": checkpoint,
            "original_url": "https://www.youtube.com/watch?v=" + video_id,
            "image_url": "https://i.ytimg.com/vi/" + video_id + "/hqdefault.jpg",
            **extra,
        }

    eligible = item("NewShort001", "2027-01-16T00:00:00.000Z")
    # YouTube IDs are 11 characters; the fixtures remain valid for the workflow.
    eligible["video_id"] = "NewShort01A"
    historic = item("OldVideo01A", "2027-01-14T23:00:00.000Z")
    disabled = item("Disabled001", "2027-01-16T01:00:00.000Z", source_id="UC" + "B" * 22, enabled=False)
    sent_video = "SentVideo001"
    sent_video = sent_video[:11]
    sent = item(sent_video, "2027-01-16T02:00:00.000Z")
    sent_other_destination = {
        "delivery_key": "old-destination",
        "video_id": sent_video,
        "status": "sent",
        "attempts": 1,
    }
    uncertain = item("Uncertain001"[:11], "2027-01-16T03:00:00.000Z")
    uncertain_key = f"{uncertain['video_id']}:{uncertain['destination']}:{uncertain['discord_channel_id']}"
    failed = item("Failed001"[:11], "2027-01-16T04:00:00.000Z")
    failed["checkpoint_published_at"] = "2027-01-17T00:00:00.000Z"
    failed_key = f"{failed['video_id']}:{failed['destination']}:{failed['discord_channel_id']}"
    exhausted = item("FailedToo01"[:11], "2027-01-16T05:00:00.000Z")
    exhausted_key = f"{exhausted['video_id']}:{exhausted['destination']}:{exhausted['discord_channel_id']}"
    history = [
        sent_other_destination,
        {"delivery_key": uncertain_key, "video_id": uncertain["video_id"], "status": "uncertain", "attempts": 1},
        {"delivery_key": failed_key, "video_id": failed["video_id"], "status": "failed", "attempts": 1},
        {"delivery_key": exhausted_key, "video_id": exhausted["video_id"], "status": "failed", "attempts": 3},
    ]
    # Use an activation instant immediately before the synthetic publication dates.
    context = {
        "stage4_activated_at": activation,
        "publication_ids": [historic["video_id"]],
        "delivery_history": history,
    }
    # JSON fixtures cannot carry callbacks; this harness binds the n8n node references directly.
    harness = r"""
const vm=require('node:vm'); const f=JSON.parse(process.argv[1]);
const refs={
 'Prepare Registry Context':{first:()=>({json:f.context})},
 'Get Existing Publications':{all:()=> (f.cached||[]).map(json=>({json}))},
 'Code in JavaScript':{all:()=> (f.sources||[]).map(json=>({json}))},
 'Code in JavaScript3':{all:()=>{throw new Error('node did not execute')}},
 'Merge Collected Publications':{all:()=>f.items.map(json=>({json}))}
}; const $=name=>refs[name]; const $execution={mode:f.mode||'manual'};
const result=vm.runInNewContext('(function(){'+f.code+'\n})()',
  { $, $execution, Date, Map, Set, Number, String, Math, JSON });
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(
        [shutil.which("node"), "-e", harness, json.dumps({"code": code, "context": context,
         "items": [eligible, historic, disabled, sent, uncertain, failed, exhausted],
         "cached": [failed], "sources": [eligible, historic, disabled, sent, uncertain, failed, exhausted]})],
        check=True, capture_output=True, text=True, timeout=10,
    )
    rows = json.loads(result.stdout)
    candidates = [row["json"] for row in rows if row["json"]["record_type"] == "candidate"]
    diagnostics = [row["json"] for row in rows if row["json"]["record_type"] == "diagnostic"]
    assert [row["video_id"] for row in candidates] == [failed["video_id"], eligible["video_id"]]
    assert candidates[1]["dry_run"] is True
    assert candidates[1]["state_json"]
    assert json.loads(candidates[1]["state_json"])["payload"] == candidates[1]["payload"]
    assert candidates[0]["attempt"] == 2
    skipped = {json.loads(row["state_json"])["video_id"]: json.loads(row["state_json"])
               for row in diagnostics if json.loads(row["state_json"])["decision"] == "skipped"}
    assert skipped[disabled["video_id"]]["reason"] == "source_disabled"


    assert skipped[uncertain["video_id"]]["reason"] == "prior_uncertain"

    cached_retry = subprocess.run(
        [shutil.which("node"), "-e", harness, json.dumps({"code": code, "context": context,
         "items": [], "cached": [failed], "sources": [failed]})],
        check=True, capture_output=True, text=True, timeout=10,
    )
    cached_rows = json.loads(cached_retry.stdout)
    cached_candidates = [row["json"] for row in cached_rows if row["json"]["record_type"] == "candidate"]
    assert [row["video_id"] for row in cached_candidates] == [failed["video_id"]]
    assert cached_candidates[0]["attempt"] == 2

    production = subprocess.run(
        [shutil.which("node"), "-e", harness, json.dumps({"code": code, "context": context,
         "items": [eligible], "sources": [eligible], "mode": "production"})],
        check=True, capture_output=True, text=True, timeout=10,
    )
    production_rows = json.loads(production.stdout)
    production_candidates = [row["json"] for row in production_rows if row["json"]["record_type"] == "candidate"]
    assert production_candidates[0]["dry_run"] is False


def test_candidate_gate_uses_cached_registry_when_live_registry_node_did_not_run():
    code = node("Prepare Discord Candidates")["parameters"]["jsCode"]
    source = {
        "source_id": "UC" + "C" * 22,
        "destination": "thailand_news",
        "enabled": True,
        "creator": "News source",
        "discord_channel_id": "123456789012345678",
        "stage3_activated_at": "2027-01-01T00:00:00Z",
        "checkpoint_published_at": "2027-01-14T00:00:00Z",
    }
    item = {
        "source_id": source["source_id"],
        "video_id": "NewShort01A",
        "title": "New item",
        "published_at": "2027-01-16T00:00:00Z",
    }
    harness = r"""
const vm=require('node:vm');const f=JSON.parse(process.argv[1]);
const refs={
 'Prepare Registry Context':{first:()=>({json:f.context})},
 'Get Existing Publications':{all:()=>[]},
 'Code in JavaScript3':{all:()=>[{json:f.source}]},
 'Code in JavaScript':{all:()=>{throw new Error('primary registry branch did not run')}},
 'Merge Collected Publications':{all:()=>[{json:f.item}]}
};const $=name=>refs[name];const $execution={id:1,mode:'production'};
const result=vm.runInNewContext('(function(){'+f.code+'\n})()',
 {$,$execution,Date,Map,Set,Number,String,Math,JSON});
process.stdout.write(JSON.stringify(result));
"""
    context = {
        "stage4_activated_at": "2027-01-01T00:00:00Z",
        "publication_ids": [],
        "delivery_history": [],
    }
    result = subprocess.run(
        [shutil.which("node"), "-e", harness,
         json.dumps({"code": code, "context": context, "source": source, "item": item})],
        check=True, capture_output=True, text=True, timeout=10,
    )
    outputs = json.loads(result.stdout)
    candidates = [row["json"] for row in outputs if row["json"]["record_type"] == "candidate"]
    assert len(candidates) == 1
    assert candidates[0]["destination"] == "thailand_news"
    assert candidates[0]["discord_channel_id"] == source["discord_channel_id"]


def test_receipt_retries_only_known_preflight_failures():
    code = node("Build Delivery Receipt")["parameters"]["jsCode"]
    candidate = {"delivery_key": "video:news:123456789012345678", "video_id": "video", "destination": "news",
                 "source_id": "UC" + "A" * 22, "published_at": "2027-01-16T00:00:00Z",
                 "discord_channel_id": "123456789012345678", "payload": {"components": []},
                 "attempt": 1, "started_at": "2027-01-16T00:00:00Z"}
    preflight = run_node_js("Build Delivery Receipt", code, {"candidate": candidate,
        "output": {"preSendFailure": True, "error": "Destination credential is unavailable or invalid"}})
    assert json.loads(preflight["json"]["state_json"])["status"] == "failed"
    ambiguous = run_node_js("Build Delivery Receipt", code, {"candidate": candidate,
        "output": {"error": {"message": "socket timed out"}}})
    assert json.loads(ambiguous["json"]["state_json"])["status"] == "uncertain"
    sent = run_node_js("Build Delivery Receipt", code, {"candidate": candidate,
        "output": {"statusCode": 200, "body": {"id": "discord-message-1", "timestamp": "2027-01-16T00:00:01Z"}}})
    sent_state = json.loads(sent["json"]["state_json"])
    assert sent_state["status"] == "sent"
    assert sent_state["discord_message_id"] == "discord-message-1"
    assert sent_state["payload"] == candidate["payload"]


def test_feed_diagnostics_keep_source_level_errors_and_empty_feeds():
    code = node("Build Feed Diagnostics")["parameters"]["jsCode"]
    channel_a = "UC" + "A" * 22
    channel_b = "UC" + "B" * 22
    sources = [
        {"source_id": channel_a, "name": "Channel A", "creator": "Channel A", "enabled": True},
        {"source_id": channel_b, "name": "Channel B", "creator": "Channel B", "enabled": True},
    ]
    harness = r"""
const vm=require('node:vm');const f=JSON.parse(process.argv[1]);
const refs={
 'Code in JavaScript':{all:()=>f.sources.map(json=>({json})),itemMatching:()=>({json:f.sources[0]})},
 'Code in JavaScript3':{all:()=>{throw new Error('fallback not used')}},
 'RSS Read':{all:()=>f.items.map(json=>({json})),itemMatching:()=>({json:f.sources[0]})},
 'Parse Fallback Publications':{all:()=>f.fallback.map(json=>({json}))},
 'Get Delivery Ledger':{all:()=>f.previous.map(json=>({json}))}
}; const $=name=>refs[name];const $input={all:()=>f.items.map(json=>({json}))};
const $execution={id:'run-123',mode:'production'};
const result=vm.runInNewContext('(function(){'+f.code+'\n})()',{$,$input,$execution,Date,Map,Set,Number,String,Array,JSON});
process.stdout.write(JSON.stringify(result));
"""
    entries = [{"id": "yt:video:abcdefghijk", "title": "New video", "isoDate": "2027-01-16T00:00:00Z"},
               {"error": {"message": "HTTP 503"}}]
    fallback = [
        {"source_id": channel_a, "video_id": "Fallback001", "published_at": "2027-01-17T00:00:00Z", "fallback_status": "recovered"},
        {"source_id": channel_b, "fallback_status": "failed", "fallback_error": "Channel page unavailable"},
    ]
    result = subprocess.run(
        [shutil.which("node"), "-e", harness,
         json.dumps({"code": code, "sources": sources, "items": entries, "fallback": fallback, "previous": []})],
        check=True, capture_output=True, text=True, timeout=10,
    )
    rows = {state["source_id"]: state for row in json.loads(result.stdout)
            if "source_id" in (state := json.loads(row["json"]["state_json"]))}
    assert rows[channel_a]["status"] == "degraded_recovered"
    assert rows[channel_a]["rss_entry_count"] == 1
    assert rows[channel_a]["rss_error_count"] == 1
    assert rows[channel_a]["newest_video_id"] == "Fallback001"
    assert rows[channel_b]["status"] == "failed"
    assert rows[channel_b]["rss_entry_count"] == 0
    assert rows[channel_a]["execution_id"] == "run-123"
    summary = json.loads(next(row["json"]["state_json"] for row in json.loads(result.stdout)
                              if row["json"]["audit_key"] == "__feed__:__collection__"))
    assert summary["status"] == "degraded"
    assert summary["rss_failure_count"] == 2
    assert summary["fallback_recovered_count"] == 1


def test_page_fallback_parser_verifies_channel_video_and_publish_time():
    channel_id = "UC" + "A" * 22
    video_id = "PopeKael001"
    task = {
        "source_id": channel_id,
        "creator": "Garage Alchemy",
        "destination": "ai_noise",
        "discord_channel_id": "1449203766069821561",
        "enabled": True,
        "checkpoint_video_id": "Previous001",
        "checkpoint_published_at": "2026-11-01T00:00:00Z",
        "stage3_activated_at": "2026-11-01T00:00:00Z",
        "tab": "videos",
    }
    channel_page = {
        "metadata": {"channelMetadataRenderer": {"externalId": channel_id}},
        "contents": {"twoColumnBrowseResultsRenderer": {"tabs": [{
            "tabRenderer": {
                "selected": True,
                "endpoint": {"commandMetadata": {"webCommandMetadata": {"url": "/videos"}}},
                "content": {"richGridRenderer": {"contents": [{
                    "richItemRenderer": {"content": {"videoRenderer": {"videoId": video_id}}}
                }]}}
            }
        }]}}
    }
    player_page = {
        "playabilityStatus": {"status": "OK"},
        "videoDetails": {"channelId": channel_id, "videoId": video_id,
                          "isPrivate": False, "isUpcoming": False, "isLive": False,
                          "title": "A real public video", "shortDescription": "Page-parser summary"},
        "microformat": {"playerMicroformatRenderer": {"isUnlisted": False,
                          "publishDate": "2026-11-12T06:29:37Z"}},
    }
    ids_code = node("Parse Fallback Video IDs")["parameters"]["jsCode"]
    video_code = node("Parse Fallback Publications")["parameters"]["jsCode"]
    harness = r"""
const vm=require('node:vm');const f=JSON.parse(process.argv[1]);
const makeTask=()=>({json:f.task});
const taskRef={all:()=>[makeTask()],itemMatching:()=>makeTask()};
const pageInput={all:()=>[{json:{statusCode:200,body:'var ytInitialData = '+JSON.stringify(f.channelPage)+';'}}]};
let refs={'Prepare Fallback Tasks':taskRef};let $=name=>refs[name];
const ids=vm.runInNewContext('(function(){'+f.idsCode+'\n})()',{$,$input:pageInput,Map,Set,JSON,String,Number,Date});
refs['Parse Fallback Video IDs']={all:()=>ids,itemMatching:i=>ids[i]};
const watchInput={all:()=>[{json:{statusCode:200,body:'var ytInitialPlayerResponse = '+JSON.stringify(f.playerPage)+';'}}]};
const result=vm.runInNewContext('(function(){'+f.videoCode+'\n})()',{$,$input:watchInput,Map,Set,JSON,String,Number,Date});
const failedInput={all:()=>[{json:{statusCode:503,body:'temporary unavailable'}}]};
const failedIds=vm.runInNewContext('(function(){'+f.idsCode+'\n})()',{$,$input:failedInput,Map,Set,JSON,String,Number,Date});
process.stdout.write(JSON.stringify({ids,result,failedIds}));
"""
    result = subprocess.run(
        [shutil.which("node"), "-e", harness,
         json.dumps({"idsCode": ids_code, "videoCode": video_code, "task": task,
                     "channelPage": channel_page, "playerPage": player_page})],
        check=True, capture_output=True, text=True, timeout=10,
    )
    output = json.loads(result.stdout)
    assert output["ids"][0]["json"]["video_id"] == video_id
    publication = output["result"][0]["json"]
    assert publication["fallback_status"] == "recovered"
    assert publication["source_id"] == channel_id
    assert publication["title"] == "A real public video"
    assert publication["published_at"] == "2026-11-12T06:29:37.000Z"
    assert output["failedIds"][0]["json"]["fallback_status"] == "failed"


def test_empty_rss_normalization_keeps_publication_merge_alive():
    code = node("Code in JavaScript1")["parameters"]["jsCode"]
    result = run_node_js("Code in JavaScript1", code, {"input": []})
    assert result == [{"json": {"collection_placeholder": True}}]
    assert node("Merge Collected Publications")["parameters"]["mode"] == "append"
    assert workflow()["connections"]["Code in JavaScript1"]["main"][0][0]["node"] == "Merge Collected Publications"


def test_retention_and_feed_sort_keep_two_per_source_and_newest_first():
    active_code = node("Prepare Active Publication Window")["parameters"]["jsCode"]
    rows = [
        {"source_id": "UC" + "A" * 22, "video_id": "OldVideo001", "published_at": "2025-01-01T00:00:00Z"},
        {"source_id": "UC" + "A" * 22, "video_id": "NewestVid01", "published_at": "2025-01-03T00:00:00Z"},
        {"source_id": "UC" + "A" * 22, "video_id": "ShortVideo1", "published_at": "2025-01-02T00:00:00Z"},
    ]
    harness = r"""
const vm=require('node:vm');const f=JSON.parse(process.argv[1]);
const $=name=>({'Merge Collected Publications':{all:()=>f.rows.map(json=>({json}))}}[name]);
const result=vm.runInNewContext('(function(){'+f.code+'\n})()',{ $, Date, Map, Set, Number, String });
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run([shutil.which("node"), "-e", harness,
        json.dumps({"code": active_code, "rows": rows})], check=True,
        capture_output=True, text=True, timeout=10)
    active = json.loads(result.stdout)
    assert [x["json"]["video_id"] for x in active] == ["NewestVid01", "ShortVideo1"]

    retention_code = node("Prepare Publication Retention")["parameters"]["jsCode"]
    retention_harness = r"""
const vm=require('node:vm');const f=JSON.parse(process.argv[1]);
const refs={
 'Get Existing Publications':{all:()=>f.prior.map(json=>({json}))},
 'Prepare Active Publication Window':{all:()=>f.current.map(json=>({json}))},
 'Code in JavaScript1':{all:()=>f.collected.map(json=>({json}))},
 'Prepare Registry Context':{first:()=>({json:f.context})}
}; const $=name=>refs[name];
const result=vm.runInNewContext('(function(){'+f.code+'\n})()',{ $, Date, Map, Set, Number, String, Math });
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run([shutil.which("node"), "-e", retention_harness,
        json.dumps({"code": retention_code, "prior": rows, "current": rows[1:], "collected": rows,
                    "context": {"publication_ids": [], "delivery_history": []}})], check=True,
        capture_output=True, text=True, timeout=10)
    state = json.loads(result.stdout)[0]["json"]
    assert set(state["stale_video_ids"]) == {"OldVideo001"}
    assert set(state["video_ids"]) == {row["video_id"] for row in rows}


def test_sorted_publication_window_and_delivery_history_are_preserved():
    sort_code = node("Code in JavaScript2")["parameters"]["jsCode"]
    feed = [
        {"source_id": "UC" + "A" * 22, "video_id": "RegularVid1", "title": "Regular", "published_at": "2025-01-02T00:00:00Z"},
        {"source_id": "UC" + "A" * 22, "video_id": "ShortVideo1", "title": "Short", "published_at": "2025-01-03T00:00:00Z"},
        {"source_id": "UC" + "B" * 22, "video_id": "OtherVid001", "title": "Other", "published_at": "2025-01-04T00:00:00Z"},
    ]
    sort_harness = r"""
const vm=require('node:vm');const f=JSON.parse(process.argv[1]);
const refs={'Code in JavaScript1':{all:()=>f.feed.map(json=>({json}))},
     'Get Existing Publications':{all:()=> (f.existing||[]).map(json=>({json}))},
 'Prepare Registry Context':{first:()=>({json:{delivery_history:f.delivery_history||[]}})}};
const $=name=>refs[name];const result=vm.runInNewContext('(function(){'+f.code+'\n})()',
  {$,Date,Map,Number,String,Set});process.stdout.write(JSON.stringify(result));
"""
    sorted = subprocess.run([shutil.which("node"), "-e", sort_harness,
        json.dumps({"code": sort_code, "feed": feed, "existing": [], "delivery_history": [
            {"delivery_id":"legacy#1","video_id":"nHf-JZVXDxM","destination":"thailand_news","status":"failed","started_at":"2026-11-04T03:01:16.867Z"},
            {"delivery_id":"valid#1","video_id":"NewShort01A","destination":"news","status":"sent","started_at":"2026-11-04T03:02:16.867Z"},
            {"delivery_id":"rejected#2","video_id":"OldVideo001","destination":"news","status":"rejected","started_at":"2026-11-04T03:02:17.867Z"},
            {"delivery_id":"bad-timestamp","video_id":"NewShort01A","destination":"news","status":"sent","started_at":"2026-11-04T03:02:16.867"}
        ]})], check=True,
        capture_output=True, text=True, timeout=10)
    publications = json.loads(sorted.stdout)[0]["json"]["publications"]
    assert [x["video_id"] for x in publications] == ["OtherVid001", "ShortVideo1", "RegularVid1"]
    receipts = json.loads(sorted.stdout)[0]["json"]["delivery_history"]
    assert [x["delivery_id"] for x in receipts] == ["valid#1", "rejected#2"]

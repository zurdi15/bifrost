"""English catalogue: mirrors es.py key for key (test_notify_catalog checks)."""

from app.notify.catalog import STATUSES

WORDS = {
    "unknown": "unknown",
    "action.restart": "Restart",
    "action.rerun": "Run again",
    "action.run": "Run now",
    "action.rollback": "Roll back",
}

MESSAGES: dict[tuple[str, str], tuple[str, list[str]]] = {
    ("node.status", "offline"): (
        "{node} offline",
        ["The agent stopped answering.[[ Last heartbeat: {hh:mm}.]]"],
    ),
    ("node.status", "degraded"): (
        "{node} degraded",
        ["Heartbeats are missing; it goes offline if this continues."],
    ),
    ("node.status", "online"): ("{node} is back", ["The agent reports again."]),
    ("node.deleted", "deleted"): ("{node} removed from the hub", []),
    ("k8s.cluster.discovered", "created"): (
        "Cluster {cluster} discovered",
        ["{distro}[[ on {node}]]."],
    ),
    ("k8s.stale", "stale"): (
        "Cluster {cluster} not answering",
        ["{error}. Its cards stay grey until it is back."],
    ),
    ("k8s.recovered", "recovered"): ("Cluster {cluster} answers again", []),
    ("k8s.workload.failing", "failing"): (
        "{workload} in {reason}",
        ["{namespace}/{workload} on {cluster}: {reason}, {restarts} restarts.", "Image {image}."],
    ),
    ("k8s.workload.recovered", "recovered"): (
        "{workload} recovered",
        ["{namespace}/{workload} is ready again."],
    ),
    ("k8s.cronjob.run", "succeeded"): ("{cronjob} finished", ["Took {duration}."]),
    ("k8s.cronjob.run", "failed"): ("{cronjob} failed", ["{failure_reason}.", "Took {duration}."]),
    ("disk.updated", "smart_failed"): (
        "Disk {serial} failing SMART",
        ["On {node}[[: {model}]]."],
    ),
    ("endpoint.status", "down"): (
        "{host} down",
        ["HTTP {status} through the gateway.", "{no_answer}"],
    ),
    ("endpoint.status", "up"): ("{host} answers again", []),
    ("endpoint.status", "cert"): (
        "Certificate for {host} expires in {cert_days} days",
        ["Renewal should have happened already."],
    ),
    ("endpoint.status", "cluster_down"): (
        "The services of {cluster} do not answer",
        ["All {count} fail through the gateway, though their pods are ready."],
    ),
    ("endpoint.status", "cluster_up"): ("The services of {cluster} answer again", []),
    ("endpoint.status", "node_down"): ("{node} not answering", ["No check answers."]),
    ("endpoint.status", "node_up"): ("{node} answers again", ["Latency {latency_ms} ms."]),
    ("image.update", "available"): ("Update available: {image}", ["Latest: {latest}."]),
    ("gitops.commit", "commit"): ("GitOps commit: {message}", ["{sha7}"]),
    ("gitops.clone.dirty", "dirty"): (
        "{node}: uncommitted local changes",
        ["{working_dir}: {changes} file(s) outside Git."],
    ),
    ("gitops.clone.behind", "behind"): (
        "{node}: clone behind",
        ["{working_dir}: {behind} commit(s) not applied."],
    ),
    ("gitops.clone.clean", "clean"): ("{node}: clone up to date", ["{working_dir}"]),
    ("action.started", "started"): ("{label} in progress", ["{target}"]),
    ("action.finished", "finished"): (
        "{label} done",
        ["{target}[[ in {duration_s} s]].", "Requested by {requested_by}."],
    ),
    ("action.failed", "failed"): ("{label} failed", ["{error}", "Requested by {requested_by}."]),
    ("backup.overdue", "overdue"): (
        "Backup {name} overdue",
        ["It was due {late} ago and has not succeeded.", "The last good one is {success_age} old."],
    ),
    ("backup.recovered", "recovered"): ("Backup {name} back on schedule", []),
    ("tailnet.device.offline", "offline"): (
        "{subject} left the tailnet",
        ["It stopped answering the coordination server."],
    ),
    ("tailnet.device.offline", "away"): ("{subject} left the tailnet", []),
    ("tailnet.device.online", "online"): ("{subject} is back on the tailnet", []),
    ("deploy.started", "started"): ("{app}: deploy in progress", ["Revision {rev7}."]),
    ("deploy.finished", "k8s"): (
        "{app} {version} deployed",
        [
            "Image {image}[[ (was {from_tag})]].",
            "Argo: Synced/Healthy[[ in {duration_s} s]] · {rev7}[[ “{commit_subject}”]].",
            "Requested by {requested_by}.",
        ],
    ),
    ("deploy.finished", "k8s_noversion"): (
        "{app} deployed",
        [
            "Image {image}[[ (was {from_tag})]].",
            "Argo: Synced/Healthy[[ in {duration_s} s]] · {rev7}[[ “{commit_subject}”]].",
            "Requested by {requested_by}.",
        ],
    ),
    ("deploy.finished", "docker"): (
        "{name} {version} deployed",
        ["Container {name} on {node}: {to_image}[[ (was {from_tag})]]."],
    ),
    ("deploy.synced", "synced"): (
        "{app} synced",
        ["Revision {rev7}[[ “{commit_subject}”]], no image change."],
    ),
    ("deploy.failed", "failed"): (
        "Deploy of {app} failed",
        ["{reason}.", "[[Image {image}. ]]Argo: {sync}/{health}."],
    ),
    ("deploy.failed", "timeout"): (
        "Deploy of {app} failed",
        [
            "Not Healthy after {timeout_min} min ({health}).",
            "[[Image {image}. ]]Argo: {sync}/{health}.",
        ],
    ),
    ("hub.upgraded", "upgraded"): ("bifrost {to} deployed", ["The hub went from {from} to {to}."]),
    ("container.event", "event"): ("{name}: {action}", ["{image}"]),
    **{("notify.external", status): ("{title}", ["{body}"]) for status in STATUSES},
    **{
        ("metric.threshold.breached", severity): (
            "{name} on {node}",
            ["[[{subject}: ]]{reading}, past the {limit} limit[[ for {duration}]]."],
        )
        for severity in ("warn", "fail")
    },
    ("metric.threshold.recovered", "recovered"): (
        "{name} on {node}: back to normal",
        ["[[{subject}: ]]{reading} (limit {limit})."],
    ),
    ("fs.mount.lost", "lost"): (
        "{mountpoint} unmounted on {node}",
        ["It is no longer among the node's mounts.[[ Device: {device}.]]"],
    ),
    ("fs.mount.stale", "stale"): (
        "{mountpoint} not responding on {node}",
        ["The mount hangs: anything reading it waits forever.[[ Device: {device}.]]"],
    ),
    ("fs.mount.recovered", "remounted"): ("{mountpoint} mounted again on {node}", []),
    ("fs.mount.recovered", "responding"): ("{mountpoint} responding again on {node}", []),
    ("device.push_gone", "gone"): (
        "{device} no longer gets notifications",
        ["Its push subscription expired[[ ({owner}'s)]]. Open the app to renew it."],
    ),
    ("notify.delivery_failed", "failed"): (
        "A notification did not arrive via {channel}",
        ["“{title}”: {error} after {attempts} attempts."],
    ),
}

# The push a phone asks for to check the path end to end (F19).
TEST_PUSH = ("Bifrost test", "If you can read this, notifications get through.")

FIXED = {
    "no_answer": "No answer through the gateway.",
    "restart_edge": "unknown",
}

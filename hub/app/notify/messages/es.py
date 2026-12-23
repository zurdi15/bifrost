"""Spanish catalogue — the contract (docs/notifications.md, F16 › Catalogue).

(topic, variant) → (title, [body lines]). `{field}` is required: a line
with a missing field is dropped. `[[…]]` is an optional segment, dropped on
its own when one of its fields is missing.
"""

from app.notify.catalog import STATUSES

WORDS = {
    "unknown": "desconocido",
    "action.restart": "Reiniciar",
    "action.rerun": "Relanzar",
    "action.run": "Lanzar ahora",
    "action.rollback": "Revertir",
}

MESSAGES: dict[tuple[str, str], tuple[str, list[str]]] = {
    ("node.status", "offline"): (
        "{node} sin conexión",
        ["El agente dejó de responder.[[ Último latido: {hh:mm}.]]"],
    ),
    ("node.status", "degraded"): (
        "{node} degradado",
        ["Faltan latidos del agente; si sigue así pasará a sin conexión."],
    ),
    ("node.status", "online"): ("{node} de vuelta", ["El agente vuelve a informar."]),
    ("node.deleted", "deleted"): ("{node} eliminado del hub", []),
    ("k8s.cluster.discovered", "created"): (
        "Clúster {cluster} detectado",
        ["{distro}[[ en {node}]]."],
    ),
    ("k8s.stale", "stale"): (
        "Clúster {cluster} sin respuesta",
        ["{error}. Sus tarjetas quedan en gris hasta que vuelva."],
    ),
    ("k8s.recovered", "recovered"): ("Clúster {cluster} responde de nuevo", []),
    ("k8s.workload.failing", "failing"): (
        "{workload} en {reason}",
        ["{namespace}/{workload} en {cluster}: {reason}, {restarts} reinicios.", "Imagen {image}."],
    ),
    ("k8s.workload.recovered", "recovered"): (
        "{workload} recuperado",
        ["{namespace}/{workload} vuelve a estar listo."],
    ),
    ("k8s.cronjob.run", "succeeded"): ("{cronjob} terminado", ["Duración {duration}."]),
    ("k8s.cronjob.run", "failed"): (
        "{cronjob} ha fallado",
        ["{failure_reason}.", "Duración {duration}."],
    ),
    ("disk.updated", "smart_failed"): (
        "Disco {serial} con SMART en fallo",
        ["En {node}[[: {model}]]."],
    ),
    ("endpoint.status", "down"): (
        "{host} caído",
        ["HTTP {status} a través del gateway.", "{no_answer}"],
    ),
    ("endpoint.status", "up"): ("{host} responde de nuevo", []),
    ("endpoint.status", "cert"): (
        "Certificado de {host} caduca en {cert_days} días",
        ["La renovación ya debería haber ocurrido."],
    ),
    ("endpoint.status", "cluster_down"): (
        "Los servicios de {cluster} no responden",
        ["Ninguno de los {count} contesta a través del gateway, aunque sus pods están listos."],
    ),
    ("endpoint.status", "cluster_up"): ("Los servicios de {cluster} responden de nuevo", []),
    ("endpoint.status", "node_down"): ("{node} sin respuesta", ["Ninguna comprobación contesta."]),
    ("endpoint.status", "node_up"): ("{node} responde de nuevo", ["Latencia {latency_ms} ms."]),
    ("image.update", "available"): (
        "Actualización disponible: {image}",
        ["Última versión: {latest}."],
    ),
    ("gitops.commit", "commit"): ("Commit en GitOps: {message}", ["{sha7}"]),
    ("gitops.clone.dirty", "dirty"): (
        "{node}: cambios locales sin commitear",
        ["{working_dir}: {changes} fichero(s) fuera de Git."],
    ),
    ("gitops.clone.behind", "behind"): (
        "{node}: clon atrasado",
        ["{working_dir}: {behind} commit(s) sin aplicar."],
    ),
    ("gitops.clone.clean", "clean"): ("{node}: clon al día", ["{working_dir}"]),
    ("action.started", "started"): ("{label} en curso", ["{target}"]),
    ("action.finished", "finished"): (
        "{label} hecho",
        ["{target}[[ en {duration_s} s]].", "Pedido por {requested_by}."],
    ),
    ("action.failed", "failed"): (
        "{label} ha fallado",
        ["{error}", "Pedido por {requested_by}."],
    ),
    ("backup.overdue", "overdue"): (
        "Backup {name} atrasado",
        ["Tocaba hace {late} y no ha salido bien.", "El último correcto es de hace {success_age}."],
    ),
    ("backup.recovered", "recovered"): ("Backup {name} al día", []),
    ("tailnet.device.offline", "offline"): (
        "{subject} fuera de la tailnet",
        ["Dejó de responder al servidor de coordinación."],
    ),
    ("tailnet.device.offline", "away"): ("{subject} fuera de la tailnet", []),
    ("tailnet.device.online", "online"): ("{subject} de vuelta en la tailnet", []),
    ("deploy.started", "started"): ("{app}: despliegue en curso", ["Revisión {rev7}."]),
    ("deploy.finished", "k8s"): (
        "{app} {version} desplegado",
        [
            "Imagen {image}[[ (antes {from_tag})]].",
            "Argo: Synced/Healthy[[ en {duration_s} s]] · {rev7}[[ «{commit_subject}»]].",
            "Pedido por {requested_by}.",
        ],
    ),
    ("deploy.finished", "k8s_noversion"): (
        "{app} desplegado",
        [
            "Imagen {image}[[ (antes {from_tag})]].",
            "Argo: Synced/Healthy[[ en {duration_s} s]] · {rev7}[[ «{commit_subject}»]].",
            "Pedido por {requested_by}.",
        ],
    ),
    ("deploy.finished", "docker"): (
        "{name} {version} desplegado",
        ["Contenedor {name} en {node}: {to_image}[[ (antes {from_tag})]]."],
    ),
    ("deploy.synced", "synced"): (
        "{app} sincronizado",
        ["Revisión {rev7}[[ «{commit_subject}»]], sin cambio de imagen."],
    ),
    ("deploy.failed", "failed"): (
        "Despliegue de {app} fallido",
        ["{reason}.", "[[Imagen {image}. ]]Argo: {sync}/{health}."],
    ),
    ("deploy.failed", "timeout"): (
        "Despliegue de {app} fallido",
        [
            "Sin llegar a Healthy en {timeout_min} min ({health}).",
            "[[Imagen {image}. ]]Argo: {sync}/{health}.",
        ],
    ),
    ("hub.upgraded", "upgraded"): ("bifrost {to} desplegado", ["El hub pasó de {from} a {to}."]),
    ("container.event", "event"): ("{name}: {action}", ["{image}"]),
    **{("notify.external", status): ("{title}", ["{body}"]) for status in STATUSES},
    **{
        ("metric.threshold.breached", severity): (
            "{name} en {node}",
            ["[[{subject}: ]]{reading}, pasado el límite de {limit}[[ desde hace {duration}]]."],
        )
        for severity in ("warn", "fail")
    },
    ("metric.threshold.recovered", "recovered"): (
        "{name} en {node}: normal",
        ["[[{subject}: ]]{reading} (límite {limit})."],
    ),
    ("fs.mount.lost", "lost"): (
        "{mountpoint} desmontado en {node}",
        ["Ya no aparece entre los montajes del nodo.[[ Dispositivo: {device}.]]"],
    ),
    ("fs.mount.stale", "stale"): (
        "{mountpoint} no responde en {node}",
        ["El montaje está colgado: quien lo lea se queda esperando.[[ Dispositivo: {device}.]]"],
    ),
    ("fs.mount.recovered", "remounted"): ("{mountpoint} montado de nuevo en {node}", []),
    ("fs.mount.recovered", "responding"): ("{mountpoint} responde de nuevo en {node}", []),
    ("device.push_gone", "gone"): (
        "{device} ya no recibe avisos",
        ["Su suscripción push caducó[[ (de {owner})]]. Abre la app para renovarla."],
    ),
    ("notify.delivery_failed", "failed"): (
        "Un aviso no llegó por {channel}",
        ["«{title}»: {error} tras {attempts} intentos."],
    ),
}

# Fixed text some variants need as a field (an alternative line, not a
# template): endpoint down without an HTTP status.
FIXED = {
    "no_answer": "Sin respuesta a través del gateway.",
    "restart_edge": "desconocido",
}

# The push a phone asks for to check the path end to end (F19).
TEST_PUSH = ("Prueba de Bifrost", "Si lees esto, los avisos llegan.")

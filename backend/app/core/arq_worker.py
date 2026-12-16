import dataclasses
import logging
import socket
from typing import Any

from arq.worker import Function, func

from app.core.arq_pool import arq_redis_settings
from app.core.logging_config import configure_logging
from app.core.sentry import init_sentry
from app.core.task_runs import install_abandoned_job_journal, journaled
from app.core.worker_watchdog import start_watchdog, stop_watchdog
from app.features.ai_writing.batches import (
    ai_batch_submit_task,
    ai_poll_batches,
    get_ai_batch_cron_jobs,
)
from app.features.ai_writing.run import ai_generate_task
from app.features.system.audit import get_audit_cron_jobs, purge_audit_log_task
from app.outbox.consumer import OUTBOX_HANDLER_MAX_TRIES, execute_outbox_handler
from app.tasks.blog_tasks import check_blog_posts_task, get_blog_cron_jobs
from app.tasks.brand_tasks import get_brand_cron_jobs, link_product_brands_task
from app.tasks.cart_tasks import (
    get_cart_abandonment_cron_jobs,
    remind_abandoned_carts_task,
)
from app.tasks.departure_tasks import (
    close_due_departures_task,
    get_departure_cron_jobs,
    publish_departure_reminders_task,
)
from app.tasks.email_tasks import EMAIL_MAX_TRIES, send_queued_email_task
from app.tasks.icecat_tasks import (
    batch_enrich_products_task,
    enrich_product_with_icecat_task,
    get_enrichment_cron_jobs,
    reproject_product_specs_task,
    scheduled_batch_enrich_task,
)
from app.tasks.inventory_tasks import (
    get_stock_reservation_cron_jobs,
    release_expired_stock_reservations_task,
)
from app.tasks.messaging_tasks import (
    get_messaging_cron_jobs,
    messaging_retention_task,
    notify_unread_messages_task,
    release_stale_conversations_task,
)
from app.tasks.payment_tasks import (
    alert_expiring_authorizations_task,
    get_payment_cron_jobs,
)
from app.tasks.pricing_tasks import (
    get_pricing_cron_jobs,
    refresh_prices_if_parameters_changed,
    refresh_sale_prices_task,
    scheduled_sale_price_refresh_task,
)
from app.tasks.restock_tasks import get_restock_cron_jobs, restock_digest_task
from app.tasks.retention_tasks import get_retention_cron_jobs, purge_journals_task
from app.tasks.stock_alert_tasks import (
    get_stock_alert_cron_jobs,
    notify_stock_alerts_task,
)
from app.tasks.supplier_file_import_tasks import import_supplier_file_task
from app.tasks.supplier_tasks import (
    check_supplier_health_task,
    get_supplier_sync_cron_jobs,
    scheduled_supplier_catalog_sync_task,
    scheduled_supplier_health_check_task,
    scheduled_supplier_inventory_sync_task,
    sync_supplier_inventory_task,
    sync_supplier_products_task,
)
from app.tasks.watch_tasks import get_watch_cron_jobs, watch_outbox_backlog_task


# Custom logging filter to suppress "already running elsewhere" messages
class SuppressAlreadyRunningFilter(logging.Filter):
    """Represents suppress already running filter."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Execute filter."""
        return "already running elsewhere" not in record.getMessage()


# One logging configuration for every process (R8 / U3), Sentry included:
# a handler crashing here was invisible as long as only the API reported.
configure_logging(service="worker")
init_sentry("worker")

# Add filter to suppress noisy "already running elsewhere" messages
# These are normal when using custom job IDs and indicate deduplication is working
arq_logger = logging.getLogger("arq.worker")
arq_logger.addFilter(SuppressAlreadyRunningFilter())

logger = logging.getLogger(__name__)


_NOT_JOURNALED = frozenset(
    {
        "execute_outbox_handler",
        "send_queued_email_task",
        "example_handler",
        # One article, asked from its admin page: an article Icecat does not
        # know marked « the » task failed and alerted, as if Icecat were down
        # (review of 17/11/2026). The batch run, journaled, covers an outage.
        "enrich_product_with_icecat_task",
    }
)


def _journal_function(entry: Any) -> Any:
    """A worker function, journaled unless it keeps its own journal."""
    if isinstance(entry, Function):
        if entry.name in _NOT_JOURNALED:
            return entry
        return dataclasses.replace(
            entry,
            coroutine=journaled(entry.coroutine, entry.name),  # type: ignore[arg-type]
        )
    name = getattr(entry, "__name__", "")
    if name in _NOT_JOURNALED or not callable(entry):
        return entry
    return journaled(entry, name)


# Redis pool pour ARQ
# Tes handlers ARQ existants
async def example_handler(_ctx: dict[str, Any], **_kwargs: Any) -> None:
    # ... logique du handler
    """Execute example handler."""
    pass


# Jobs arq gives up on before running them are journaled too.
install_abandoned_job_journal()


async def _on_startup(ctx: dict[str, Any]) -> None:
    await start_watchdog(ctx)
    # A new version may price differently with no write to trigger a refresh.
    await refresh_prices_if_parameters_changed(ctx)


class WorkerSettings:
    """Represents worker settings."""

    functions = [
        alert_expiring_authorizations_task,
        # Fonction générique pour les handlers outbox. `max_tries` lui est propre :
        # la politique de retry vit dans app/outbox/consumer.py et ne doit pas
        # dépendre du défaut global (qui s'applique aux tâches de sync).
        func(
            execute_outbox_handler,
            name="execute_outbox_handler",
            max_tries=OUTBOX_HANDLER_MAX_TRIES,
        ),
        example_handler,
        # E-mails journaled by the mailer and sent off the request
        func(
            send_queued_email_task,
            name="send_queued_email_task",
            max_tries=EMAIL_MAX_TRIES,
        ),
        # Tâches fournisseurs (multi-distributeurs, liste lue en base à
        # chaque tick du planificateur)
        sync_supplier_products_task,
        sync_supplier_inventory_task,
        check_supplier_health_task,
        scheduled_supplier_catalog_sync_task,
        scheduled_supplier_inventory_sync_task,
        scheduled_supplier_health_check_task,
        # Import d'un catalogue fichier volumineux (déposé dans le stockage)
        import_supplier_file_task,
        # Tâches Icecat
        enrich_product_with_icecat_task,
        batch_enrich_products_task,
        scheduled_batch_enrich_task,
        reproject_product_specs_task,
        # Relance des paniers abandonnés (événement cart.abandoned → e-mail)
        remind_abandoned_carts_task,
        # Hygiène du stock : libération des réservations sans issue de paiement
        release_expired_stock_reservations_task,
        # Prix vitrine matérialisés (rafraîchis quand un taux ou une marge change)
        refresh_sale_prices_task,
        scheduled_sale_price_refresh_task,
        # Rappels réseaux sociaux des départs groupés
        publish_departure_reminders_task,
        close_due_departures_task,
        # Alertes « me prévenir »
        notify_stock_alerts_task,
        # Réassort du stock local : récapitulatif quotidien aux préparateurs
        restock_digest_task,
        # Rétention du journal d'audit des administrateurs
        purge_audit_log_task,
        purge_journals_task,
        watch_outbox_backlog_task,
        # Messagerie : avis de messages non lus, libération des conversations
        notify_unread_messages_task,
        release_stale_conversations_task,
        messaging_retention_task,
        link_product_brands_task,
        # Blog « Conseils » : contrôle quotidien des articles publiés
        check_blog_posts_task,
        # AI writing: one queued draft (no automatic retry: a call is paid)
        func(ai_generate_task, name="ai_generate_task", max_tries=1),  # type: ignore[arg-type]
        # AI writing, catalogue batches: built and sent once (a batch is
        # paid), collected by the cron below even with the module off.
        func(ai_batch_submit_task, name="ai_batch_submit_task", max_tries=1),  # type: ignore[arg-type]
        ai_poll_batches,
        # ... tes autres handlers
    ]

    # Cron jobs : synchronisation fournisseurs (un jeu par fournisseur enregistré)
    # + enrichissement Icecat récurrent (drainage du backlog non-enrichi)
    # + balayage horaire des réservations de stock expirées.
    # Always scheduled, whatever SHOP_MODE: the ticks do nothing without an
    # active, configured supplier allowed to sync, nor with the Icecat module
    # off — so switching either back on from the admin needs no restart.
    cron_jobs = (
        get_supplier_sync_cron_jobs()
        + get_enrichment_cron_jobs()
        + get_stock_reservation_cron_jobs()
        + get_pricing_cron_jobs()
        + get_cart_abandonment_cron_jobs()
        + get_departure_cron_jobs()
        + get_stock_alert_cron_jobs()
        + get_restock_cron_jobs()
        + get_audit_cron_jobs()
        + get_payment_cron_jobs()
        + get_retention_cron_jobs()
        + get_watch_cron_jobs()
        + get_messaging_cron_jobs()
        + get_brand_cron_jobs()
        + get_blog_cron_jobs()
        + get_ai_batch_cron_jobs()
    )

    # NOTE: Le polling de l'outbox est géré par un service dédié (outbox-poller)
    # pas besoin de cron job ici

    # Every run of the background tasks is journaled (task_runs) and a failure
    # alerts — they used to fail with nothing but a log line (audit
    # fonctionnel 2026-11). The outbox handlers and the e-mails have their own
    # journal and retry policy; they are left as they are.
    functions = [_journal_function(entry) for entry in functions]
    cron_jobs = [
        dataclasses.replace(job, coroutine=journaled(job.coroutine, job.name))
        for job in cron_jobs
    ]

    redis_settings = arq_redis_settings()
    # A stuck worker (blocked loop, Redis lost) ends itself and Docker starts
    # a fresh one: « unhealthy » alone restarted nothing (Z3).
    on_startup = _on_startup
    on_shutdown = stop_watchdog
    job_timeout = 600  # Augmenté pour les tâches de sync qui peuvent prendre du temps
    keep_result = 3600
    # Défaut pour les tâches sans politique propre (sync fournisseurs, Icecat).
    # Les handlers outbox ont le leur, cf. `functions` ci-dessus.
    max_tries = 5
    # Le worker écrit une clé de santé dans Redis à cet intervalle ; arq lui donne
    # un TTL de `interval + 1` s. À 60 s la marge était d'une seconde, donc des
    # « unhealthy » fantômes dès que la boucle prenait du retard sous charge.
    health_check_interval = 20
    # Une clé PAR CONTENEUR. La clé arq par défaut est dérivée du seul nom de
    # queue : avec `replicas: 2`, une réplique vivante rafraîchissait la clé de
    # sa jumelle morte et le healthcheck ne voyait jamais la panne. `arq --check`
    # s'exécute dans le conteneur qu'il teste, il recalcule donc le même nom.
    health_check_key = f"arq:queue:health-check:{socket.gethostname()}"

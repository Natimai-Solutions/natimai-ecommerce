"""Messages to the shop's operator, in the operator's language.

Alerts (``ALERT_WEBHOOK_URL``) and the staff notifications are read by the
person who runs the shop, not by customers: they are rendered here, server
side, in the language of the runtime setting ``operator_locale`` — the shop's
default language when it is not set (decision of 18/11/2026: an English
speaker starting a shop must be able to run it).

Each message is a key with an English and a French template; ``{name}``
placeholders take the values given. A new alert adds its key here, in both
languages (``app/tests/test_operator_messages.py`` checks it).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: key → (English, French)
MESSAGES: dict[str, tuple[str, str]] = {
    # --- Background tasks -------------------------------------------------
    "tasks.failed": (
        "Task “{name}” failed: {error}",
        "Tâche « {name} » a échoué : {error}",
    ),
    "tasks.partial": (
        "Task “{name}” finished with errors: {error}",
        "Tâche « {name} » s'est terminée avec des erreurs : {error}",
    ),
    "supplier.sync_failed": (
        "Catalogue sync of {supplier} failed: {error}",
        "Synchronisation catalogue {supplier} en échec : {error}",
    ),
    # --- Outbox / workers -------------------------------------------------
    "outbox.stuck": (
        "Event queue stuck: an event has been waiting for {minutes} min "
        "(payments, invoices, e-mails are no longer processed). Check the "
        "outbox-poller service.",
        "File d'événements bloquée : un événement attend depuis {minutes} min "
        "(paiements, factures, e-mails ne sont plus traités). Vérifiez le "
        "service outbox-poller.",
    ),
    "outbox.event_abandoned": (
        "Outbox event {event_type} ({event_id}) abandoned after {tries} "
        "attempts: {error}",
        "Événement outbox {event_type} ({event_id}) abandonné après {tries} "
        "tentatives : {error}",
    ),
    "outbox.handler_abandoned": (
        "Outbox handler {handler} abandoned after {tries} attempts (event "
        "{event_id}, type {event_type}): {error}. Replay it from “System status”.",
        "Traitement outbox {handler} abandonné après {tries} tentatives "
        "(événement {event_id}, type {event_type}) : {error}. Rejouez-le depuis "
        "« État du système ».",
    ),
    "outbox.health_error": (
        "Health check in error: {error}",
        "Contrôle de santé en erreur : {error}",
    ),
    "outbox.degraded": (
        "Outbox degraded: {orphaned} orphaned job(s), {missing} missing job(s) "
        "(recovery {recovery}).",
        "Outbox dégradé : {orphaned} job(s) orphelin(s), {missing} job(s) "
        "manquant(s) (reprise {recovery}).",
    ),
    "outbox.recovery_on": ("on", "active"),
    "outbox.recovery_off": ("OFF", "DÉSACTIVÉE"),
    "outbox.recovered": ("Outbox back to healthy.", "Outbox rétabli."),
    # --- E-mails ----------------------------------------------------------
    "email.abandoned": (
        "E-mail abandoned after {tries} attempts ({event_type}): {error}. "
        "Check the e-mail provider; other e-mails may be failing too (e-mail "
        "log).",
        "E-mail abandonné après {tries} tentatives ({event_type}) : {error}. "
        "Vérifiez le fournisseur d'e-mails ; d'autres envois échouent peut-être "
        "(journal des e-mails).",
    ),
    # --- Departures -------------------------------------------------------
    "departures.below_threshold": (
        "Cut-off passed, threshold not reached: {names}. Close them (forcing) "
        "or push the date back from “Grouped departures”. Until then, new "
        "orders go to the following departure (opened in advance for a "
        "recurring one); with none, to no departure.",
        "Date limite passée, seuil non atteint : {names}. Clôturez (en forçant) "
        "ou repoussez la date depuis « Départs groupés ». D'ici là, les nouvelles "
        "commandes vont au départ suivant (ouvert d'avance pour un départ "
        "récurrent) ; sans départ suivant, à aucun.",
    ),
    # --- Payments ---------------------------------------------------------
    "payments.receipts_kept": (
        "Order {order}: settled by payment {payment}, but {count} pending "
        "payment(s) already carry money received ({amounts}). Settle it by hand "
        "(refund, or move it to the balance) from the order page.",
        "Commande {order} : réglée par le paiement {payment}, mais {count} "
        "paiement(s) en attente portent déjà des versements reçus ({amounts}). À "
        "régler à la main (remboursement ou report sur le solde) depuis la fiche "
        "de la commande.",
    ),
    "payments.auto_capture_refused": (
        "Automatic capture refused for payment {payment} (order {order}): "
        "{error}. Capture it by hand.",
        "Capture automatique refusée pour le paiement {payment} (commande "
        "{order}) : {error}. À capturer à la main.",
    ),
    "payments.void_refused": (
        "Authorisation release refused for payment {payment} (order {order}, "
        "cancelled): {error}. Release it at the provider.",
        "Annulation d'autorisation refusée pour le paiement {payment} (commande "
        "{order} annulée) : {error}. À libérer chez le prestataire.",
    ),
    "payments.authorization_expiring": (
        "Card authorisation of {amount} {currency} (payment {payment}, order "
        "{order}) authorised {age} d ago: it expires within {validity} d "
        "without capture. Capture it from Payments, or cancel the order to "
        "release it.",
        "Autorisation carte de {amount} {currency} (paiement {payment}, commande "
        "{order}) autorisée il y a {age} j : elle expire sous {validity} j sans "
        "capture. Capturer depuis Paiements, ou annuler la commande pour la "
        "libérer.",
    ),
    "shipping.cancelled_order_in_transit": (
        "Order {order} cancelled while {count} parcel(s) are already with the "
        "carrier ({refs}): recover or stop them, then close their shipment.",
        "Commande {order} annulée alors que {count} colis sont déjà chez le "
        "transporteur ({refs}) : à récupérer ou arrêter, puis clôturer leur "
        "expédition.",
    ),
    "shipping.refunded_order_in_transit": (
        "Order {order} fully refunded while {count} parcel(s) are with the "
        "carrier: recover or stop them, or close their shipment if the goods "
        "stay with the customer.",
        "Commande {order} remboursée en totalité alors que {count} colis sont "
        "chez le transporteur : à récupérer ou arrêter, ou clôturer leur "
        "expédition si la marchandise reste au client.",
    ),
    "stock.paid_without_stock": (
        "Order {order} paid without stock: its reservation had been released "
        "and {count} item(s) are no longer available ({items}). Restock or "
        "refund.",
        "Commande {order} payée sans stock : sa réservation avait été libérée et "
        "{count} article(s) ne sont plus disponibles ({items}). À réapprovisionner "
        "ou à rembourser.",
    ),
    "gift_cards.refund_shortfall": (
        "Order {order} refunded: gift card credit already spent, to recover "
        "by hand — {details}",
        "Commande {order} remboursée : avoir de cartes cadeaux déjà dépensé, à "
        "récupérer manuellement — {details}",
    ),
    "gift_cards.shortfall_item": (
        "{code}: {missing} {currency} (account {account})",
        "{code} : {missing} {currency} (compte {account})",
    ),
    "gift_cards.partial_refund_review": (
        "Order {order} partly refunded: it issued gift cards ({codes}). Cancel "
        "them in “Gift cards” if the refund concerns them.",
        "Commande {order} remboursée en partie : elle a émis des cartes cadeaux "
        "({codes}). À annuler dans « Cartes cadeaux » si le remboursement les "
        "concerne.",
    ),
    "loyalty.points_not_reclaimed": (
        "Refund of order {order}: {points} loyalty point(s) already spent or "
        "converted could not be taken back.",
        "Remboursement de la commande {order} : {points} point(s) de fidélité "
        "déjà dépensés ou convertis n'ont pas pu être repris.",
    ),
    "invoice.identity_incomplete": (
        "Invoice not issued: the seller identity is incomplete ({missing}). "
        "Fill it in Settings → Legal identity.",
        "Facture non émise : l'identité du vendeur est incomplète ({missing}). "
        "Complétez-la dans Réglages → Identité légale.",
    ),
    # --- Staff notifications of payment events (e-mail / Slack) ----------
    "notify.payment.authorized": ("Payment authorised", "Paiement autorisé"),
    "notify.payment.captured": ("Payment validated", "Paiement validé"),
    "notify.payment.completed": ("Payment validated", "Paiement validé"),
    "notify.payment.rejected": ("Payment refused", "Paiement refusé"),
    "notify.payment.failed": ("Payment failed", "Paiement échoué"),
    "notify.payment.refunded": ("Refund done", "Remboursement effectué"),
    "notify.payment.cancelled": ("Payment cancelled", "Paiement annulé"),
    "notify.payment.amount_mismatch": (
        "⚠ Inconsistent amount received — action required",
        "⚠ Montant encaissé incohérent — action requise",
    ),
    "notify.payment.awaiting_validation": (
        "New order to handle — payment to validate",
        "Nouvelle commande à traiter — paiement à valider",
    ),
    "notify.payment.document_required": (
        "New order to handle — purchase order expected",
        "Nouvelle commande à traiter — bon de commande attendu",
    ),
    # Payment types, when the payment's method has no name of its own.
    "notify.method.payzen": ("Card (PayZen)", "Carte bancaire (PayZen)"),
    "notify.method.paypal": ("PayPal", "PayPal"),
    "notify.method.manual_cash": ("Cash", "Espèces"),
    "notify.method.manual_check": ("Cheque", "Chèque"),
    "notify.method.manual_transfer": ("Bank transfer", "Virement bancaire"),
    "notify.method.po_public": ("Purchase order", "Bon de commande"),
    # --- Messaging: a customer message waits for the team -------------------
    "messaging.staff_subject": (
        "New customer message — {number} ({channel})",
        "Nouveau message client — {number} ({channel})",
    ),
    "messaging.staff_body": (
        "A customer wrote in conversation {number} ({channel}) and nobody has "
        "read it for ten minutes. Open it in the back-office: {url}",
        "Un client a écrit dans la conversation {number} ({channel}) et "
        "personne ne l'a lu depuis dix minutes. Ouvrez-la dans "
        "l'administration : {url}",
    ),
    "messaging.digest_subject": (
        "Messaging: {todo} to do, {mine} for you",
        "Messagerie : {todo} à traiter, {mine} pour vous",
    ),
    "messaging.digest_body": (
        "This morning: {todo} conversation(s) to take, {mine} in your hands, "
        "{pending} waiting for the customer. {url}",
        "Ce matin : {todo} conversation(s) à prendre, {mine} entre vos mains, "
        "{pending} en attente du client. {url}",
    ),
    "messaging.channel.customer_service": ("customer service", "service client"),
    "messaging.channel.technical": ("technical support", "support technique"),
    "messaging.channel.sales": ("sales", "service commercial"),
    # --- Blog « Conseils »: the editorial review --------------------------
    "blog.submitted_subject": (
        "Article to review: {title}",
        "Article à relire : {title}",
    ),
    "blog.submitted_body": (
        "{author} submitted the article “{title}” for review. Read it, then "
        "publish it or return it to its author: {url}",
        "{author} a soumis l'article « {title} » à relecture. Relisez-le, "
        "puis publiez-le ou renvoyez-le à son auteur : {url}",
    ),
    "blog.returned_subject": (
        "Article returned to draft: {title}",
        "Article renvoyé en brouillon : {title}",
    ),
    "blog.returned_body": (
        "{editor} returned your article “{title}” to draft with this "
        "comment: {comment} — {url}",
        "{editor} a renvoyé votre article « {title} » en brouillon avec ce "
        "commentaire : {comment} — {url}",
    ),
    "blog.published_subject": (
        "Article published: {title}",
        "Article publié : {title}",
    ),
    "blog.published_body": (
        "{editor} published your article “{title}”; it is visible on the "
        "shop from {date}. {url}",
        "{editor} a publié votre article « {title} » ; il est visible sur la "
        "boutique à partir du {date}. {url}",
    ),
    "blog.maintenance": (
        "Blog « Conseils »: {count} published article(s) need attention — "
        "{hidden} cite products no longer shown, {review} are due to be read "
        "again, {stale} have a translation to review. {url}",
        "Blog « Conseils » : {count} article(s) publié(s) à reprendre — "
        "{hidden} citent des produits qui ne sont plus affichés, {review} sont "
        "à relire, {stale} ont une traduction à revoir. {url}",
    ),
    # --- Restock of the warehouse stock -----------------------------------
    "inventory.restock_digest": (
        "Restock: {count} product(s) newly at or below their threshold "
        "({total} to restock in all). {url}",
        "Réassort : {count} article(s) viennent de passer sous leur seuil "
        "({total} à réapprovisionner en tout). {url}",
    ),
    # --- Quote requests sent to the support address -----------------------
    "quote.subtitle_account": (
        "Request sent from a customer's cart.",
        "Demande transmise depuis le panier client.",
    ),
    "quote.subtitle_public": (
        "Request sent from the public cart.",
        "Demande transmise depuis le panier public.",
    ),
    "quote.subtitle_page": (
        "Request sent from a page of the shop: {origin}.",
        "Demande transmise depuis une page de la boutique : {origin}.",
    ),
    "quote.origin": ("Origin", "Origine"),
    "quote.origin.brand": ("brand {name}", "marque {name}"),
    "quote.origin.product": ("product {name}", "produit {name}"),
    "quote.origin.pack": ("configuration {name}", "configuration {name}"),
    "quote.origin.article": ("article {name}", "article {name}"),
    "quote.user": ("Account", "Utilisateur"),
    "quote.email": ("E-mail", "Email"),
    "quote.name": ("Name", "Nom"),
    "quote.phone": ("Phone", "Téléphone"),
    "quote.address": ("Delivery address", "Adresse de livraison"),
    "quote.notes": ("Notes", "Notes"),
    # --- AI writing -------------------------------------------------------
    "ai.budget_threshold": (
        "AI writing: {spent} USD spent this month, {pct} % of the {budget} USD "
        "budget (Admin → Settings → AI).",
        "Rédaction IA : {spent} USD dépensés ce mois-ci, {pct} % du plafond de "
        "{budget} USD (Admin → Réglages → IA).",
    ),
    "ai.budget_reached": (
        "AI writing: the monthly budget of {budget} USD is reached ({spent} USD "
        "spent); new drafts are refused until next month or a higher budget.",
        "Rédaction IA : plafond mensuel de {budget} USD atteint ({spent} USD "
        "dépensés) ; les nouveaux brouillons sont refusés jusqu'au mois "
        "prochain ou jusqu'à un plafond plus élevé.",
    ),
    "ai.auth_failed": (
        "AI writing: Anthropic refused the API key (authentication or "
        "permission). Check ANTHROPIC_API_KEY in the server's environment.",
        "Rédaction IA : Anthropic refuse la clé d'API (authentification ou "
        "permission). Vérifiez ANTHROPIC_API_KEY dans l'environnement du "
        "serveur.",
    ),
    "ai.price_unknown": (
        "AI writing: the model {model} has no price in the cost table; it was "
        "counted at the highest price. Update app/features/ai_writing/costs.py.",
        "Rédaction IA : le modèle {model} n'a pas de tarif dans la table des "
        "coûts ; il a été compté au tarif le plus cher. Mettez à jour "
        "app/features/ai_writing/costs.py.",
    ),
    "ai.batch_failed": (
        "AI writing: batch {batch} ended with {failed} of {total} items failed "
        "({pct} %). Check Admin → AI writing → Batches; the failed items can "
        "be resubmitted.",
        "Rédaction IA : le lot {batch} s'est terminé avec {failed} éléments en "
        "échec sur {total} ({pct} %). Voir Admin → Rédaction IA → Lots ; les "
        "éléments en échec peuvent être relancés.",
    ),
    "ai.batch_stuck": (
        "AI writing: batch {batch} is still running at Anthropic after {hours} "
        "hours (submitted {submitted}). Its results are kept 29 days; check "
        "that the worker polls the batches.",
        "Rédaction IA : le lot {batch} est toujours en cours chez Anthropic "
        "après {hours} heures (envoyé le {submitted}). Ses résultats sont "
        "gardés 29 jours ; vérifiez que le worker relève les lots.",
    ),
    "ai.batch_submit_uncertain": (
        "AI writing: sending batch {batch} ({items} items) failed on a timeout "
        "or a cut connection ({sent}); Anthropic may have received it and "
        "bill it. Its estimate (${amount}) is counted as spent. Check the "
        "batches in the Anthropic console before sending these items again.",
        "Rédaction IA : l'envoi du lot {batch} ({items} éléments) a échoué sur "
        "un délai dépassé ou une connexion coupée ({sent}) ; Anthropic l'a "
        "peut-être reçu et le facturera. Son estimation ({amount} $) est "
        "comptée comme dépensée. Vérifiez les lots dans la console Anthropic "
        "avant de relancer ces éléments.",
    ),
    "notify.subject": (
        "[Payments] {label} — order {order}",
        "[Paiements] {label} — commande {order}",
    ),
    # --- Returns ------------------------------------------------------------
    "returns.staff_subject": (
        "New return request {number} — order {order} ({reason})",
        "Nouvelle demande de retour {number} — commande {order} ({reason})",
    ),
    "returns.staff_body": (
        "{customer} asks to return {units} unit(s) of order {order}, reason: "
        "{reason}. Nothing is to be sent back before the team accepts the "
        "return. Open the return in the back-office: {url}",
        "{customer} demande le retour de {units} article(s) de la commande "
        "{order}, motif : {reason}. Rien ne doit être renvoyé avant "
        "l'accord de l'équipe. Ouvrez le retour dans l'administration : "
        "{url}",
    ),
    "returns.reason.withdrawal": ("withdrawal", "rétractation"),
    "returns.reason.defect": ("defect", "défaut"),
    "returns.reason.wrong_item": ("delivery error", "erreur de livraison"),
    "returns.refund_failed": (
        "Refund of return {number} (order {order}): the payment provider "
        "failed to refund {amount} on payment {payment}. The return waits "
        "with an amount outstanding: retry from the return in the back-office.",
        "Remboursement du retour {number} (commande {order}) : le prestataire "
        "de paiement n'a pas remboursé {amount} sur le paiement {payment}. Le "
        "retour attend avec un montant restant : relancez-le depuis le retour "
        "dans l'administration.",
    ),
    "returns.credit_note_failed": (
        "Return {number} is refunded but its credit note could not be issued: {error}",
        "Le retour {number} est remboursé mais son avoir n'a pas pu être "
        "émis : {error}",
    ),
    # --- Journal lines (task runs, event queue, shipping history) ----------
    # Written into a journal the operator reads in the back office, so in the
    # operator's language at the time of the event.
    "tasks.run.errors": (
        "{count} error(s) during the run",
        "{count} erreur(s) pendant l'exécution",
    ),
    "tasks.run.interrupted": (
        "interrupted (timeout or shutdown)",
        "interrompue (délai ou arrêt)",
    ),
    "tasks.run.abandoned": (
        "abandoned before running: {reason}",
        "abandonnée avant exécution : {reason}",
    ),
    "outbox.event.abandoned_note": (
        "abandoned: its processing never completes (poller interrupted)",
        "abandonné : son traitement n'aboutit jamais (poller interrompu)",
    ),
    "outbox.event.dismissed_note": (
        "dismissed by {admin} — ",
        "écarté par {admin} — ",
    ),
    "shipping.leg.next": (
        "Moved on to the next leg",
        "Passage au tronçon suivant",
    ),
    "shipping.leg.next_batch": (
        "Moved on to the next leg (lot)",
        "Passage au tronçon suivant (lot)",
    ),
    "shipping.leg.completed": (
        "Leg completed, moving on to the next leg",
        "Tronçon terminé, progression vers le tronçon suivant",
    ),
    "shipping.leg.activated": (
        "Leg activated in the sequence",
        "Tronçon activé dans la séquence",
    ),
    "shipping.consolidation.warehouse": (
        "Warehouse consolidation {order}",
        "Regroupement entrepôt {order}",
    ),
    "gift_card.note.bought": (
        "Bought — order {order}",
        "Achetée — commande {order}",
    ),
    "payments.amount_mismatch_reason": (
        "Amount received {received} {currency} != order total {expected}: "
        "order held in {status}, stock not confirmed.",
        "Montant encaissé {received} {currency} != total commande {expected} : "
        "commande bloquée en {status}, stock non confirmé.",
    ),
    # --- Readiness report (python -m app.scripts.release_readiness) --------
    "readiness.title": ("Readiness before opening", "Préparation à l'ouverture"),
    "readiness.line": ("{marker}{name}: {value}", "{marker}{name} : {value}"),
    "readiness.failed": (
        "{count} check(s) to deal with before opening.",
        "{count} contrôle(s) à traiter avant ouverture.",
    ),
    "readiness.passed": ("Every check passes.", "Tous les contrôles passent."),
    "readiness.enrichment.name": ("Icecat enrichment", "Enrichissement Icecat"),
    "readiness.enrichment.none": ("no active product", "aucun produit actif"),
    "readiness.enrichment.none_hint": (
        "The catalogue is empty: run a supplier synchronisation.",
        "Le catalogue est vide : lancer une synchronisation fournisseur.",
    ),
    "readiness.enrichment.value": (
        "{enriched}/{total} active products ({pct} %)",
        "{enriched}/{total} produits actifs ({pct} %)",
    ),
    "readiness.enrichment.hint": (
        "Below {threshold} %, the storefront is nearly empty: widen Icecat "
        "(Full offer) or plan a display without specifications.",
        "Sous {threshold} %, la vitrine est presque vide : élargir Icecat "
        "(offre Full) ou prévoir un affichage sans specs.",
    ),
    "readiness.categories.name": (
        "Products attached to a category",
        "Rattachement des catégories",
    ),
    "readiness.categories.value": (
        "{count} active product(s) without category_id",
        "{count} produit(s) actif(s) sans category_id",
    ),
    "readiness.categories.hint": (
        "Without a category, a product escapes the filters and gets no default "
        "tax rate: run the backfill.",
        "Sans catégorie, le produit échappe aux filtres et ne bénéficie "
        "d'aucun taux de taxe par défaut : faire le backfill.",
    ),
    "readiness.fx.name": ("Age of exchange rates", "Fraîcheur des taux de change"),
    "readiness.fx.none": ("no active rate", "aucun taux actif"),
    "readiness.fx.none_hint": (
        "No conversion possible: create at least the rate of the currency of "
        "supplier costs.",
        "Aucune conversion possible : créer au moins le taux de la devise "
        "des coûts fournisseurs.",
    ),
    "readiness.fx.stale_item": ("{code} ({days} d)", "{code} ({days} j)"),
    "readiness.fx.all_recent": ("all recent", "tous récents"),
    "readiness.fx.value": (
        "{count} currency(ies): {detail}",
        "{count} devise(s) — {detail}",
    ),
    "readiness.fx.hint": (
        "A rate older than {days} days skews selling prices: refresh it from "
        "the admin screen.",
        "Un taux de plus de {days} jours fausse les prix de vente : le "
        "rafraîchir depuis l'écran admin.",
    ),
    "readiness.publication.name": (
        "Publication of the catalogue",
        "Publication du catalogue",
    ),
    "readiness.publication.none": ("no enriched product", "aucun produit enrichi"),
    "readiness.publication.none_hint": (
        "Nothing to publish: see the enrichment check above.",
        "Rien à publier : voir le contrôle d'enrichissement ci-dessus.",
    ),
    "readiness.publication.value": (
        "{blocked}/{enriched} enriched product(s) hidden: {no_customs} without "
        "a resolved customs rate, {no_weight} without a weight",
        "{blocked}/{enriched} produit(s) enrichi(s) masqué(s) — {no_customs} "
        "sans taux de douane résolu, {no_weight} sans poids",
    ),
    "readiness.publication.hint": (
        "Enter the customs rate by category (PUT "
        "/admin/categories/<id>/customs-rate, effective rate duties + TDL) and "
        "fill in the missing weights. Detail by category: GET "
        "/admin/catalog/publication-report.",
        "Saisir le taux de douane par catégorie (PUT "
        "/admin/categories/<id>/customs-rate, taux effectif droits + TDL) et "
        "compléter les poids manquants. Détail par catégorie : GET "
        "/admin/catalog/publication-report.",
    ),
    "readiness.import_costs.name": (
        "Import cost parameters",
        "Coûts d'import paramétrés",
    ),
    "readiness.import_costs.value": (
        "declaration fee: {configured}/{places} customs clearance place(s); "
        "insurance: {insurance} % (0 = not charged)",
        "frais de déclaration : {configured}/{places} lieu(x) de "
        "dédouanement ; assurance : {insurance} % (0 = non facturée)",
    ),
    "readiness.import_costs.hint": (
        "Fill in places.customs_declaration_fee on the customs clearance place "
        "(charged once per shipment) and the transport insurance (Settings → "
        "Prices) at the real rate of the policy.",
        "Renseigner places.customs_declaration_fee sur le lieu de dédouanement "
        "(facturé une fois par expédition) et l'assurance transport "
        "(Réglages → Prix) au taux réel de la police.",
    ),
    "readiness.storage.name": (
        "Volume of attachments",
        "Volumétrie des pièces jointes",
    ),
    "readiness.storage.value": (
        "{count} file(s), {megabytes} MB",
        "{count} fichier(s), {megabytes} Mo",
    ),
    "readiness.storage.hint": (
        "Informative: compare with the space of the storage volume.",
        "Informatif : à comparer à l'espace du volume de stockage.",
    ),
}


def operator_locale() -> str:
    """The operator's language: ``operator_locale``, else the shop's default."""
    from app.core import runtime_settings

    for key in ("operator_locale", "shop_default_locale"):
        try:
            value = runtime_settings.peek(key)
        except Exception:  # noqa: BLE001 - unknown setting / no snapshot
            value = None
        if isinstance(value, str) and value.strip():
            return value.strip().lower()[:2]
    return "fr"


def operator_text(key: str, locale: str | None = None, **params: Any) -> str:
    """The message ``key`` in the operator's language, filled with
    ``params``. An unknown key comes back as is (never a crash in an alert)."""
    templates = MESSAGES.get(key)
    if templates is None:
        logger.warning("Unknown operator message %s", key)
        return key
    lang = (locale or operator_locale())[:2]
    template = templates[1] if lang == "fr" else templates[0]
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        logger.warning("Operator message %s: missing values in %s", key, params)
        return template


async def alert(key: str, *, source: str = "backend", **params: Any) -> bool:
    """Post the operator message ``key`` to the alert webhook."""
    from app.core.alerting import send_alert

    return await send_alert(operator_text(key, **params), source=source)


__all__ = ["MESSAGES", "alert", "operator_locale", "operator_text"]

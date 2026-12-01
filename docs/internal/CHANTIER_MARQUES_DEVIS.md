# Chantier — pages marque, devis et configurations

Document de travail du 30/11/2026, écrit après lecture du code ; les
décisions du §6 sont prises (30/11/2026). Un lot livré sort du plan de
travail ; il reste décrit ici comme référence, marqué **livré** (détail dans
le CHANGELOG).

**État** : tous les lots livrés (30/11/2026). La vérification du 01/12/2026
(§9) a trouvé des défauts à corriger, des choix à valider et des manques :
ils sont listés au §9 et reportés au plan de travail.

## Pourquoi

La boutique vend sur stock fournisseur, sans stock local : une commande
spéciale plutôt qu'un stock à brader. Le marché (Polynésie française,
équipement informatique professionnel) est petit. Il faut donc proposer des
NAS, des switchs, des onduleurs **sans les stocker**, et se distinguer d'un
vendeur en ligne par le conseil : une sélection courte par marque, un prix
quand il peut être affiché, un devis quand il ne le peut pas, et des
configurations complètes plutôt que des références isolées.

Quatre lots, D en deux temps :

| Lot | Contenu | Taille | Dépend de |
|---|---|---|---|
| A | Page marque enrichie : texte long, modèles recommandés, bloc devis | M | — (le bouton devis attend B) |
| B | Demande de devis sans panier, depuis une marque ou un produit | S à M | — |
| C | Produit « sur devis » : prix masqué ou indicatif, pas d'ajout au panier | M | B |
| D1 | Configurations (packs) : présentation et devis | M | B, C conseillé |
| D2 | Achat direct d'une configuration, avec remise | L | D1 |

Ordre décidé : **B, A, C, D1, D2**. A et B suffisent pour mettre en ligne
une première page marque.

Les décisions sont au §6.

---

## 1. Ce qui existe

**Marques** (lot BR, livré) :

- `brands` : `name`, `description` (500 caractères, traduite via
  `translations`, `BRAND_FIELDS = ("description",)`), logo (`media_id`),
  `slug`, `is_validated` ; `brand_aliases` pour les autres orthographes
  (`backend/app/features/product/models/brand.py`).
- Vitrine : `/marque/<slug>` (`frontend/src/pages/BrandPage.vue`, store
  `brandPage`), rendue côté serveur : logo, description, nombre d'articles,
  une grille des premiers produits et un lien vers le catalogue filtré.
- API : `GET /brands/page/{slug}`, `GET /brands/showcase`, `GET /brands/sitemap`,
  admin `/admin/brands` (`backend/app/api/routes/brand_pages.py`), écran
  *Marques* (`admin-frontend/src/pages/BrandsPage.vue`).

**Devis** (module `quotes`) :

- Une demande part **toujours d'un panier** : `POST /cart/quote-request`
  (client connecté, panier serveur) ou `POST /cart/guest-quote-request`
  (visiteur, captcha, lignes envoyées par le navigateur, `items` obligatoire).
  Dialogue `QuoteRequestDialog.vue`, ouvert depuis le panier seulement.
- `quote_requests` : contact, `notes` (1 000 caractères), `items_snapshot`,
  statut (`requested` → `in_progress` → `quoted` → `won` / `lost` /
  `cancelled`), puis le devis émis (`quote_number` « DEV-AAAA-NNNNN »,
  `quote_snapshot`, `valid_until`, 30 jours par défaut —
  `QUOTE_VALIDITY_DAYS`), PDF, e-mail.
- Le client accepte dans *Mon compte → Devis* : le panier est reconstruit aux
  prix du devis (`carts.quote_request_id`, `_install_quote_in_cart`). Un devis
  qui contient une ligne **hors catalogue** (`product_id` nul) n'est pas
  commandable en ligne (`quote.not_orderable`).
- Admin *Devis* (`QuoteRequestsPage.vue`) : les lignes proposées viennent du
  panier ; on peut ajouter une ligne libre (hors catalogue, signalée), mais
  **pas choisir un article du catalogue**.
- Chaque demande ouvre une conversation (motif `quote`) quand la messagerie
  est allumée (`messaging/links.py`, `open_for_quote`).

**« Sur devis » aujourd'hui, par accident** : la vitrine affiche « Sur devis »
quand le prix vaut 0 (`ProductCard.vue`, `ProductPage.vue`, `isQuote`), sans
offre dans le JSON-LD. Mais le bouton reste « Ajouter au panier », aucun
réglage ne dit « cet article se vend sur devis », un prix fixe à 0 bloque la
publication (`fixed_price_missing`) et, pour un article importé, 0 veut dire
« pas encore calculé ».

**Sur commande** : `availability_mode` (`stock`, `on_demand`, `continuous`,
`lot`), délai fournisseur (`suppliers.lead_time_days`), départs groupés avion
/ bateau : déjà en place, rien à ajouter ici.

**Articles liés** : `product_links` (`accessory`, `alternative`) et
`category_links` : des suggestions, pas une configuration (ni quantités, ni
prix d'ensemble).

**Sélections de l'accueil** : `homepage_blocks` + `homepage_block_items`
(`content/homepage_collections.py`) : des listes ordonnées de produits, sans
texte par produit et liées à l'accueil.

---

## 2. Lot B — demande de devis sans panier (S à M) — **livré**

À faire en premier : A, C et D s'appuient dessus.

**Besoin** : depuis une page marque (« j'ai besoin d'un NAS pour 10 postes »)
ou une fiche produit (« 12 exemplaires, installés »), envoyer une demande
sans remplir de panier, avec zéro, un ou plusieurs articles et un texte.

**Modèle** (`quote_requests`, une migration) :

- `context_type` (`cart` par défaut, `brand`, `product`, puis `pack` au lot
  D) et `context_id` (UUID, nul pour `cart`) : mêmes noms que dans la
  messagerie. Les demandes existantes prennent `cart`.
- `notes` passe de 1 000 à 2 000 caractères (le besoin s'y décrit).

**API** : un point d'entrée, `POST /cart/quote-request/direct`, module
`quotes`, connecté ou non :

- corps : `context_type`, `context_id`, `items` (0 à n lignes
  `{product_id, quantity}`), `notes`, et pour un visiteur `customer_email`,
  `customer_name`, `customer_phone` (captcha et limite de débit du point
  d'entrée visiteur) ;
- le serveur lit lui-même le nom, la référence et le prix du client pour
  chaque article : aucun prix ne vient du navigateur (le point d'entrée
  visiteur actuel recopie ceux qu'on lui envoie) ;
- `notes` obligatoire quand `items` est vide ;
- nouveaux codes d'erreur, dans les deux catalogues
  (`shared/utils/src/apiErrors/{en,fr}.json`) : `cart.quote.need_required`,
  `cart.quote.context_not_found` ;
- même suite que les demandes actuelles : persistance avant l'e-mail,
  e-mail au support (gabarit `quote_request`, à rendre sans ligne), message à
  l'opérateur, conversation `quote` dont le sujet nomme la marque ou le
  produit.

**Vitrine** :

- `QuoteRequestDialog.vue` reçoit un contexte et des lignes pré-remplies
  (aujourd'hui il lit le panier) ; la page de confirmation est réutilisée.
- **Toutes** les fiches produit : un lien discret « Plusieurs exemplaires,
  une configuration ? Demander un devis » sous le bouton d'achat, quantité
  reprise.
- Page marque : le bloc devis du lot A.
- Textes dans `src/i18n/{fr,en}.ts`.

**Admin** (*Devis*) :

- colonne et filtre « Origine » (panier, marque X, produit Y), avec le lien ;
- **choisir un article du catalogue** en ajoutant une ligne (aujourd'hui
  seule la ligne libre existe) : sans cela un devis né sans panier ne serait
  jamais commandable en ligne ;
- une demande sans ligne s'ouvre sur un devis vide.

**Réglage** : la validité par défaut d'un devis (30 jours, en dur) devient un
paramètre système (`quote_validity_days`), **15 jours** par défaut : des prix
fournisseur et un change qui bougent ne tiennent pas un mois.

**Tests** : intégration sur base réelle (la demande finit en commande) :
demande sans ligne, avec lignes, visiteur et connecté, prix relus côté
serveur, devis émis puis accepté ; test du catalogue d'erreurs.

---

## 3. Lot A — page marque enrichie (M) — **livré**

**Besoin** : une page marque qui présente et conseille : pourquoi la marque,
quelques modèles choisis avec « pour qui », un appel au devis, puis le reste
du catalogue de la marque.

**Modèle** (une migration) :

- `brands.long_description` (texte, traduit : ajouté à `BRAND_FIELDS`), même
  rendu et même nettoyage que le corps des pages de contenu
  (`content_pages.body_html`) ; `description` reste le résumé (en-tête,
  balise meta).
- `brands.hero_media_id` (image de bandeau, facultative, médiathèque).
- Table `brand_highlights` : `brand_id`, `product_id`, `position`, `label`
  (« TPE, 5 postes », 60 caractères), `pitch` (une à deux phrases, 240
  caractères), `translations` (JSONB, pour `label` et `pitch`), unicité
  `(brand_id, product_id)`, suppression en cascade des deux côtés.

Une table dédiée plutôt que les sélections de l'accueil : celles-ci n'ont pas
de texte par produit et leur cycle de vie (dates, audiences) ne sert pas ici.

**API** :

- `GET /brands/page/{slug}` renvoie en plus `long_description`, `hero` et
  `highlights` (`{ product: ProductPublic, label, pitch }`, dans l'ordre),
  filtrés par ce que le catalogue a le droit de montrer
  (`storefront_conditions`) : un modèle dépublié ou en fin de vie disparaît
  de la sélection sans intervention.
- Admin : `PUT /admin/brands/{id}/highlights` remplace la liste entière en
  un appel (ordre compris), pour ne pas refaire les PUT en parallèle de
  l'ancien écran d'accueil ; l'écran signale les modèles de la sélection qui
  ne sont plus visibles.

**Vitrine** (`BrandPage.vue`), dans cet ordre :

1. en-tête : bandeau, logo, nom, résumé ;
2. « Notre sélection » : cartes larges, étiquette « pour qui », accroche,
   prix ou « Sur devis », délai « sur commande » ;
3. bloc devis : « Besoin d'un conseil ou d'une configuration ? » → dialogue
   du lot B avec `context_type = brand` (masqué si le module `quotes` est
   éteint) ;
4. texte long ;
5. « Tous les produits <marque> » : la grille actuelle et le lien vers le
   catalogue filtré.

Sans texte long ni sélection, la page reste celle d'aujourd'hui. SEO : le
titre et la description actuels, plus un JSON-LD `ItemList` de la sélection.

**Admin** (*Marques*) : le dialogue d'une marque gagne deux onglets, « Page »
(bandeau, texte long et sa traduction) et « Sélection » (recherche d'un
article de la marque, étiquette, accroche, monter / descendre).

**Suite** : `pnpm gen:types`, i18n fr / en des deux interfaces, tests de la
route (sélection filtrée, traductions, ordre), CHANGELOG.

**Hors code** : écrire les textes et choisir les modèles, marque par marque
(§7).

---

## 4. Lot C — produit « sur devis » (M) — **livré**

**Besoin** : décider qu'un article ne s'achète pas directement : prix
masqué ou indicatif, bouton « Demander un devis ». Pour les références
volatiles ou à allocation (déjà prévu au plan de travail, risques), et pour
ce qui ne se vend bien qu'accompagné.

**Modèle** (`products`, une migration) :

- `sale_mode` : `direct` (défaut) ou `quote` ;
- `quote_price_hint` : `from` (défaut : « À partir de … F », le prix
  calculé habituel, sans engagement) ou `none` (« Sur devis », prix masqué).

Le prix à 0 cesse de vouloir dire « sur devis » : la vitrine lit `sale_mode`.
Un article `direct` sans prix reste non publiable ou « prix indisponible »,
comme le veut déjà `publication_blockers`.

**Règles côté serveur** :

- ajout au panier refusé : `cart.item.quote_only` (409, dans les deux
  catalogues) ; un article déjà dans un panier au moment du changement
  devient indisponible sur la ligne, avec ce motif ;
- **exception** : le panier reconstruit depuis un devis accepté
  (`carts.quote_request_id`) accepte ces articles, au prix du devis ; le
  contrôle se fait donc à l'ajout et au passage de commande, pas dans
  `_install_quote_in_cart` ;
- avec `none`, les prix ne sortent pas de l'API publique (`ProductPublic`,
  recherche, comparateur, sélections) : un prix masqué ne se lit pas dans le
  navigateur ;
- recherche : ces articles sortent des tranches de prix et passent en fin de
  tri par prix (fait le 01/12/2026 : ils ne répondent plus non plus aux
  filtres de prix) ;
- pas d'offre dans le JSON-LD ni de prix dans un flux marchand.

**Vitrine** : `ProductCard`, `ProductPage`, comparateur, liste d'envies,
panier : « Sur devis » ou « À partir de », bouton « Demander un devis »
(dialogue du lot B, article et quantité pré-remplis) à la place d'« Ajouter
au panier » ; l'alerte de retour en stock n'est pas proposée.

**Admin** :

- fiche produit : « Mode de vente » et « Prix affiché » ;
- liste des produits : filtre et action groupée « passer sur devis /
  en vente directe » ;
- le devis émis montre le prix calculé du jour comme point de départ (c'est
  déjà le cas quand la ligne vient du catalogue).

**Plus tard, si besoin** : une règle automatique (par fournisseur, catégorie
ou seuil de prix) qui met un article sur devis à l'import.

**Tests** : intégration sur base réelle : refus à l'ajout et à la commande,
devis accepté puis commandé avec un article sur devis, prix absent des
réponses publiques.

---

## 5. Lot D — configurations (packs)

**Besoin** : vendre une solution (« NAS 4 baies + 2 disques + onduleur »,
« réseau TPE : switch + 2 bornes ») plutôt qu'une boîte ; c'est ce qui se
compare mal à un prix en ligne et ce qui justifie une commande spéciale.

**Choix de fond** : une configuration est une **liste d'articles du
catalogue avec leurs quantités**, pas un article de plus. À la commande, ce
sont les composants qui sont réservés, achetés au fournisseur, expédiés et
facturés. Un « vrai » article composé (nomenclature, stock et facturation
propres) toucherait la commande, le stock, les commandes fournisseur et les
factures : écarté.

### D1 — présentation et devis (M) — **livré**

**Modèle** (une migration) :

- `packs` : `name`, `slug`, `summary`, `description` (texte long),
  `media_id`, `brand_id` (facultatif : la configuration s'affiche sur la page
  de la marque), `is_published`, `position`, `translations` ;
- `pack_items` : `pack_id`, `product_id`, `quantity`, `position`,
  `is_optional`, `note` (« pour la sauvegarde », traduite).

**API** : `GET /packs/page/{slug}`, `GET /packs` (publiées, par marque),
sitemap ; admin `/admin/packs`. Le prix affiché est la **somme des prix du
client** pour les composants obligatoires (« à partir de », sur le mode de
transport le moins cher) ; la configuration est disponible si tous ses
composants obligatoires le sont, son délai est le plus long des leurs ; un
composant sur devis (lot C) met toute la configuration sur devis.

**Vitrine** : page `/configuration/<slug>` (rendue côté serveur) :
présentation, composants avec quantités, options à cocher, total indicatif,
bouton « Demander un devis pour cette configuration » (lot B,
`context_type = pack`, lignes pré-remplies, options choisies comprises).
Les configurations d'une marque apparaissent sur sa page (lot A) et la fiche
d'un composant renvoie vers « Fait partie de … ».

**Admin** : écran *Configurations* (composition, ordre, options, textes,
publication) ; alerte quand un composant n'est plus vendable.

**Prestations** (installation, paramétrage) : en D1 elles passent par le
devis, en ligne libre. Une ligne libre rend le devis non commandable en
ligne ; pour l'éviter il faut des **articles de service** (sans stock ni
expédition, comme la carte cadeau) : petit lot à part, à décider (§6).

### D2 — achat direct de la configuration (L) — **livré**

Décidé le 30/11/2026 : lancé à la suite de D1, sans attendre ses retours.

**Ce qui a été fait, et pourquoi c'est différent du découpage ci-dessous.** Un
panier n'a qu'une ligne par produit (`cart_items` est unique sur le panier et
le produit) et le panier de la vitrine vit dans le navigateur, recopié vers
le serveur : une ligne ne peut pas porter l'étiquette d'une configuration
sans casser ce fonctionnement. La remise est donc lue dans le contenu du
panier : une configuration publiée avec remise, dont chaque composant
obligatoire est présent dans sa quantité, est « complète » (autant de fois
que les quantités le permettent) et sa remise s'applique à ces composants.
Elle passe par `order_lines.discount_amount`, le canal des codes promo, que
factures et avoirs suivent déjà ; sur une ligne qu'un code promo couvre
aussi, la plus forte des deux s'applique, sans cumul. C'est la
recommandation annoncée au §6 (calcul propre, transporté par le canal
existant), appliquée.
Touche le panier, les prix et la commande : tests d'intégration sur base
réelle obligatoires.

Découpage d'origine, tel qu'il a été traité :

- ~~Composants liés par un identifiant de groupe (`cart_items.pack_id`,
  `pack_group`)~~ : remplacé par la lecture du contenu du panier (ci-dessus).
  Le panier montre « Configuration X complète : −Y » ; la commande garde la
  part des configurations et les nomme (`orders.pack_discount_amount`,
  `orders.pack_discounts`) ; la facture imprime deux lignes (01/12/2026).
- Remise accordée seulement si la configuration est complète ; retirer un
  composant obligatoire la fait tomber : **fait**.
- Mécanisme de la remise : calcul propre, porté par la remise par ligne
  (décision 7). **Effet sur les avoirs et remboursements partiels : non
  tranché** — aujourd'hui la remise reste sur les composants gardés (§9).

---

## 6. Décisions

### Prises le 30/11/2026

1. **Ordre** : B, A, C, D1, puis D2.
2. **Lot B** — le lien « Demander un devis » figure sur toutes les fiches
   produit.
3. **Lot B** — validité par défaut d'un devis : 15 jours, réglable.
4. **Lot C** — un produit sur devis affiche « à partir de … F » par défaut ;
   le prix masqué reste possible article par article.
5. **Lot D2** — lancé d'office après D1.

6. **Lot D** — adresse des pages : `/configuration/<slug>`.
7. **Lot D2** — mécanisme de la remise : calcul propre, porté par la remise
   par ligne des codes promo, sans cumul avec eux (§5, D2).

### Attendues

1. **Lot D** — articles de service (installation, paramétrage) vendables en
   ligne. Proposé : oui, en petit lot (S) entre D1 et D2, sur le modèle de
   la carte cadeau (ni stock ni expédition) ; sans eux une configuration
   « installée » ne s'achète que par devis. À confirmer.

---

## 7. Hors code

- Choisir les marques et, pour chacune, 4 à 8 modèles rangés par besoin ;
  vérifier ce que le grossiste livre vers la Polynésie et la garantie
  constructeur (retour Tahiti → Europe).
- Écrire les textes de marque et les accroches (français, puis anglais).
- Fixer les conditions commerciales d'une commande spéciale : acompte,
  validité du devis, délais annoncés par mode de transport.

## 8. Hors périmètre

- Configurateur libre (le client compose son NAS disque par disque).
- Article composé avec nomenclature, stock et facturation propres.
- Pages catégorie indexables (M9 du plan de travail) et pages « par besoin »
  hors marque : à reprendre après le lot A, sur le même modèle.

---

## 9. Vérification du 01/12/2026

Relecture du code livré (diff `b1af467..f348c99`) par six relecteurs
indépendants (argent et commandes, prix masqués, devis depuis une page,
pages marque, configurations, règles du dépôt), chaque constat contre-vérifié
par trois sceptiques ; puis audit du plan puce par puce (46 puces : 30
faites, 13 partielles, 3 non faites). 30 constats, 28 confirmés, 1 contesté,
1 rejeté.

**Corrigé le 01/12/2026** (commits `e552733` à `f5a988c`) : les 22 défauts
confirmés et le constat contesté, les deux propositions (6 : sélection ouverte
mais limitée aux produits en vente ; 7 : article sur devis publiable sans prix
calculable), les manques ci-dessous et les articles de service ; chaque lot de
corrections a été relu et ses défauts confirmés corrigés à leur tour (18
constats). Le détail est dans le CHANGELOG. Ce qui reste est en fin de
section.

### Défauts confirmés

Argent et commandes :

1. **Coupon consommé pour rien** (`cart.py`, checkout) : quand la remise de
   configuration l'emporte sur toutes les lignes, le code promo ne rapporte
   rien mais il est enregistré sur la commande et `consume_coupon` décompte
   un usage (coupon à usage unique perdu). Le récapitulatif l'affiche comme
   appliqué. — M
2. **Facture et détail de commande** : `order.discount_amount` additionne
   code et configuration, mais la facture l'imprime sous « Remise — code X » ;
   une commande sans code affiche « Remise » sans dire laquelle ; le suivi
   client et le détail admin ne montrent la remise que s'il y a un code. — S
3. Une carte cadeau mise dans une configuration est remisée (les codes promo
   l'excluent) : la carte émise vaut moins que son montant. Refuser une carte
   cadeau comme composant. — S
4. `packs[].amount` du récapitulatif surestime la part de la configuration
   quand un code l'emporte sur une ligne. — S

Prix masqués (« sur devis », aucun prix) :

5. **L'estimation de livraison publique** (`GET /cart/estimate/product/…`)
   calcule sur le prix réel : il se lit à travers la valeur déclarée. — S
6. **La recherche filtre et trie sur le prix réel** (`price_min` /
   `price_max`) : en resserrant l'intervalle on retrouve le prix masqué. Le
   CHANGELOG disait à tort qu'aucun prix masqué ne sort (corrigé). — S
7. **Le prix « à partir de » d'un parent** prend une déclinaison au prix
   masqué (`refresh_parent_from_variants`). — S

Devis :

8. **Demande de devis depuis le panier refusée** quand le panier contient un
   article passé sur devis : le dialogue recopie d'abord le panier
   (`PUT /cart/items`), qui refuse l'article. — S
9. Une demande faite depuis un produit à déclinaisons (déclinaison non
   choisie) garde le parent : le devis émis ne peut pas être commandé
   (`cart.product.has_variants` à l'acceptation). — S
10. La recherche « article du catalogue » de l'admin *Devis* propose les
    archivés et les parents à déclinaisons : devis non commandable. Le prix
    de départ est le prix de référence en cache, pas celui du groupe du
    client. — S
11. Visiteur : après un refus (e-mail invalide, besoin manquant…), le jeton
    anti-robot n'est pas renouvelé ; toute nouvelle tentative échoue. — S
12. Visiteur anonyme : 10 demandes / 10 min (limite des comptes) au lieu de
    5 (limite des formulaires publics). — S
13. La conversation ouverte par une demande de page sans texte dit « envoyée
    depuis mon panier ». — S
14. L'aide de l'admin indique encore « 30 jours par défaut » pour la validité
    (réglage : 15). — S

Pages marque et configurations :

15. **« Notre sélection » montre au client connecté les prix visiteur** : le
    rendu serveur est anonyme et le navigateur ne recharge pas. — S
16. **Fusionner deux marques efface la sélection** de la marque fusionnée et
    détache ses configurations. — S
17. Médiathèque : une image utilisée par une configuration (image, texte) ou
    seulement dans un texte traduit d'une marque peut être supprimée. — S
18. **Achat direct d'une configuration** : une option sur devis cochée, ou un
    composant parent à déclinaisons, part dans le panier local puis bloque à
    la caisse. — S
19. Ajouter une configuration remet au mode d'import par défaut un article
    déjà au panier sur un autre mode. — S
20. Configurations de la page marque et « Fait partie de » non rechargées au
    changement de langue ; réponse tardive possible d'une autre marque ;
    admin *Marques* : réponse tardive de la sélection d'une autre marque. — S
21. Nom de la configuration non traduit dans le panier et le récapitulatif. — S
22. Comparateur : un article sur devis y garde « Ajouter au panier ». — S

Contesté (1 sceptique sur 3) : une déclinaison « sur devis, à partir de »
sous un parent « sur devis, aucun prix » montre son prix ; à corriger par
prudence (le « aucun prix » du parent doit l'emporter).

### Choix faits à l'implémentation, à valider

**Validés le 01/12/2026** : les cinq premiers ci-dessous (remise lue dans le
panier ; cumul avec promotion catalogue et prix de groupe, pas avec un code ;
une unité pour une seule configuration ; remise gardée sur les composants
conservés en cas de retour partiel ; pas de remise sur la commande d'un devis)
ainsi que le prix « à partir de » d'une configuration sur le mode par défaut.
Restent en discussion : la sélection ouverte à toute marque et la publication
d'un article sur devis sans prix.

- **Remise D2 lue dans le contenu du panier** : un client qui achète les
  mêmes articles un par un a la remise ; la commande ne dit pas quelle
  configuration l'a justifiée.
- **Remise de configuration et promotion catalogue se cumulent** (la remise
  porte sur le prix payé, promotion ou prix de groupe compris) ; seul le code
  promo ne se cumule pas. Plafond 50 %, options jamais remisées.
- **Une unité compte pour une seule configuration**, la plus avantageuse
  d'abord (pas forcément la meilleure combinaison pour le client).
- **Retour partiel** : la remise reste sur les composants gardés (pas de
  reprise) — c'est la question « avoirs » restée ouverte.
- Pas de remise de configuration sur la commande d'un devis émis.
- Prix « à partir de » d'une configuration sur le mode d'import par défaut
  de chaque composant (le plan disait : le moins cher) ; délai de la
  configuration non affiché.
- Sélection d'une marque ouverte à tout article (accessoire d'une autre
  marque possible) ; configurations de la marque affichées avec les cartes
  standard, entre la sélection et le bloc devis.
- Un article « sur devis » encore sans prix calculé reste non publiable
  (même en « aucun prix ») : une référence en allocation jamais chiffrée ne
  peut pas être mise en ligne sur devis.

### Manques relevés le 01/12/2026 (tous traités depuis)

- Panier : un article passé sur devis n'est pas marqué indisponible sur sa
  ligne (le refus n'apparaît qu'à la caisse) — prévu au §4.
- Recherche : tranches de prix et tri par prix pour les articles sur devis
  (§4).
- Admin *Produits* : filtre par mode de vente (§4).
- Admin *Devis* : lien vers la marque / le produit / la configuration
  d'origine (§2).
- Admin *Configurations* : l'alerte ne signale que les composants invisibles,
  pas ceux passés sur devis, non chiffrés ou à déclinaisons (§5).
- Délai d'une configuration (le plus long de ses composants) (§5).
- Commande et facture : nommer la configuration remisée (§5 D2).
- Page configuration et fiche d'un article sur devis : le bouton « Demander
  un devis » reste quand le module *Devis* est éteint.
- Sitemap : une configuration dont aucun composant n'est visible y figure.
- Base : pas de contrainte d'unicité `(pack_id, product_id)` sur
  `pack_items` (seul l'admin l'empêche).
- `POST /cart/guest-quote-request` recopie toujours les prix envoyés par le
  navigateur (constat du §1, corrigé seulement pour le nouveau point
  d'entrée).
- Tests : aucun ne va jusqu'à la commande pour une demande de page, ni pour
  le refus d'un article sur devis au checkout, ni pour la commande d'un devis
  contenant un article sur devis.
- Articles de service vendables en ligne : à confirmer (§6).

### Ce qui reste après les corrections du 01/12/2026

- **À décider** : une déclinaison comme composant d'une configuration est
  refusée (la vitrine ne montre jamais une déclinaison seule) ; la rendre
  possible demanderait de l'afficher sur la page configuration.
- Un parent dont les déclinaisons ont des suppléments garde le prix de base
  saisi : une déclinaison masquée à supplément nul a ce même prix (cas
  antérieur, marginal).
- Admin *Produits* : le filtre « sur devis » ne liste pas les déclinaisons
  qui héritent du mode de leur parent.
- Modules *Devis* et *Messagerie* éteints : « Nous contacter » renvoie à
  l'adresse de contact de la boutique ; sans adresse renseignée, aucun bouton.
- Les cartes de configuration (page marque, fiche produit) n'affichent pas
  le délai, seule la page configuration le montre.
- Page marque : passer d'un compte à un autre sans déconnexion ne recharge
  pas les prix (comme l'accueil).
- Factures en français seulement (existant) : les noms de configuration y
  sont en français.
- Hors code (§7) : marques, modèles, textes et accroches, conditions
  commerciales.

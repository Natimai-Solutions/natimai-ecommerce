# Chantier — blog « Conseils »

Document de travail du 01/12/2026, écrit après lecture du code (quatre
relectures de l'existant, trois conceptions indépendantes comparées).
**Livré le 01/12/2026 : lots 0 à 3**, relus puis corrigés (voir CHANGELOG). Restent les points hors code du §12. Décisions prises le 01/12/2026 (§10) : les
recommandations sont retenues, avec deux changements — les rôles de
rédaction arrivent dès le lot 1 (§8), et la newsletter devient un chantier à
prévoir, inscrit au plan de travail.

## Pourquoi

Une boutique de matériel professionnel sur stock fournisseur vend par le
conseil. Des articles « Quel NAS pour 10 postes ? », « Switch géré ou non
géré », « Installer un onduleur », un cas client, une nouveauté de marque :
ils attirent la recherche Google, rassurent un acheteur pro et mènent aux
pages marque, aux configurations et au devis livrés par le chantier
précédent.

Proposition : un blog appelé **« Conseils »** (`/conseils`), module éteint
par défaut, dont chaque article peut citer des produits et des
configurations et se terminer par une demande de devis.

---

## 1. Ce qui existe et sera réutilisé

- **Pages de contenu** (`features/content/models.py`, `ContentPage` ; routes
  `api/routes/content_pages.py` ; admin `PagesPage.vue` ; vitrine
  `DbContentPage.vue`) : titre, corps HTML, publié ou non, traductions,
  images de la médiathèque, rendu côté serveur nettoyé par DOMPurify. Fait
  pour quelques pages fixes : ni date de publication, ni couverture, ni
  résumé, ni rubrique, ni liste, ni route dynamique (une page créée dans
  l'admin avec un autre slug n'a pas d'URL publique).
- **Traductions** (`core/content_i18n.py`) : `clean_translations`,
  `translation_status`, `translated_values` — un tuple de champs à ajouter.
- **Éditeur** (`RichTextEditor.vue`, `q-editor`) : gras, italique, titres
  h2/h3, listes, lien, image de la médiathèque (avec `srcset`), ligne. Ni
  tableau, ni citation, ni vidéo, ni nettoyage du collé.
- **Médiathèque** (`MediaPicker.vue`, `media_usages()` qui empêche de
  supprimer une image utilisée).
- **Référencement** : `usePageMeta`, `utils/seo.ts` (JSON-LD, fil d'Ariane),
  `src-ssr/middlewares/seo.ts` (plan du site : `fetchSlugs` comme pour les
  marques et configurations), rendu serveur avec `preFetch` et store comme
  `BrandPage.vue`.
- **Commerce** : `ProductCard` alimentées par `GET /product/by-ids` (prix du
  visiteur, produits non publiés déjà écartés, 12 au plus), `PackCard`,
  `QuoteRequestDialog` avec contexte de page.
- **Socle** : modules (`features/system/modules.py`), audit des actions
  admin, tâches ARQ, jeton d'aperçu (`create_preview_token`), alertes à
  l'opérateur (`operator_messages.py`).

**Ce qui manque et que le blog doit traiter** :
- aucun nettoyage du HTML côté serveur (pas de nh3 ni bleach) ;
- le rendu serveur renvoie HTTP 200 pour une page absente (« soft 404 »,
  déjà au plan de travail §7) ;
- pas de hreflang possible : la langue vient de la requête, pas de l'URL
  (changer cela toucherait tout le site) ;
- la médiathèque et la recherche de produits admin sont réservées au
  superuser (un rôle « rédacteur » obligerait à les ouvrir).

---

## 2. Modèle de données

Nouveau dossier `backend/app/features/blog/`, une migration (montée et
descente vérifiées), `pnpm gen:types`.

**`blog_posts`** (hérite de `Base`) :
- `slug` (80, unique), `kind` — rubrique en liste fermée : `guide`,
  `comparatif`, `actualite`, `cas_client` ;
- `title` (200), `excerpt` (300), `body_html` (texte), `seo_title` (70) et
  `seo_description` (160) facultatifs ;
- `cover_media_id` (médiathèque, sans cascade : la suppression d'une image
  utilisée est bloquée) ;
- `status` : `draft` (brouillon), `in_review` (soumis à relecture),
  `published` ; et `published_at` : visible quand publié **et** date
  atteinte ; une date future vaut programmation, sans tâche planifiée ;
- `author_id` (qui a écrit) et `reviewed_by_id` (qui a publié), pour le
  suivi interne ; l'auteur affiché reste « L'équipe <boutique> » ;
- `brand_id`, `category_id` facultatifs (lien vers la marque et le catalogue
  filtré) ;
- `quote_cta` (bloc devis en fin d'article, oui par défaut) ;
- `review_after` (date à laquelle relire l'article ; +12 mois pour un guide) ;
- `translations` (JSONB), index sur la publication, la rubrique, la marque.

**`blog_post_products`** (comme `brand_highlights`) : article, produit, ordre,
étiquette traduite ; 12 au plus. **`blog_post_packs`** : article,
configuration, ordre.

L'article ne porte jamais de prix : les cartes produits affichent le prix du
jour et du client.

Reportés : tags, versions, redirections d'anciens slugs, compteurs.

## 3. API

Publiques (module `blog` requis, textes dans la langue du visiteur) :
- `GET /blog/posts?kind=&brand_id=&product_id=&page=&size=` — cartes ;
- `GET /blog/posts/{slug}` — l'article, avec les **identifiants** des
  produits et configurations liés (pas les produits eux-mêmes : leurs prix
  dépendent du client, la vitrine les charge par `by-ids`), 3 articles
  proches ;
- `GET /blog/sitemap`.

Admin (rôles du §8) : liste paginée (recherche, rubrique, état brouillon /
à relire / programmé / publié, auteur, traduction manquante ou à revoir, à
relire), création, modification par id, suppression ; transitions
`POST /admin/blog/posts/{id}/submit` (brouillon → à relire),
`/publish` (→ publié ou programmé), `/return-to-draft` (avec un commentaire
à l'auteur) ; aperçu d'un brouillon par jeton (lot 1, nécessaire à la
relecture) ; statistiques (lot 3).

Codes d'erreur dans les deux catalogues : `blog.post.not_found`,
`blog.post.slug.invalid`, `blog.post.slug.taken`,
`blog.post.publish.missing_fields`, `blog.post.product.not_found`,
`blog.post.pack.not_found`, `blog.post.too_many_products`,
`blog.post.transition.forbidden` (un rédacteur qui tente de publier, ou de
modifier un article publié).

HTML nettoyé **à l'enregistrement** par nh3 (nouvelle dépendance, liste
blanche : titres, paragraphes, listes, liens, images, citation, tableau ;
pas d'iframe au départ), en plus de DOMPurify à l'affichage.

## 4. Vitrine

- `/conseils` (liste, filtre par rubrique), `/conseils/<slug>` (article),
  plus tard `/conseils/rubrique/<rubrique>` ; routes avant la route
  « page introuvable ».
- Article : couverture, rubrique, date (affichée pour les actualités), corps,
  « Produits cités » (cartes au prix du visiteur), configurations liées, lien
  marque ou catalogue, bloc devis (lot 2), articles proches.
- Lien « Conseils » dans l'en-tête, le menu mobile et le pied de page, quand
  le module est allumé.

## 5. Référencement

- Balises `article` : image Open Graph (la couverture), dates de publication
  et de modification, JSON-LD `BlogPosting` et fil d'Ariane (Accueil ›
  Conseils › Article).
- Titre et description SEO, sinon titre et résumé.
- Plan du site : `/conseils` et chaque article publié.
- Pages 2 et suivantes de la liste en `noindex`.
- Pas de hreflang (§1) ; un article non traduit affiche l'avis « disponible
  en français seulement », comme les pages.
- Flux RSS `/conseils/rss.xml` : lot 3.

## 6. Admin

Écran *Conseils* (dérivé de *Pages*) :
- liste paginée avec états (brouillon, programmé, publié), « EN manquant »,
  « EN à revoir », « produit masqué », « à relire » ;
- formulaire plein écran : contenu par langue (éditeur avec images de la
  médiathèque), produits et configurations liés (recherche, ordre,
  étiquette, alerte si un produit n'est plus visible), publication
  (couverture, rubrique, marque, catégorie, date, bloc devis, « Voir sur le
  site »), SEO avec compteurs de caractères.

## 7. Liens avec le commerce

- **Lot 1** : produits et configurations liés, marque, catégorie.
- **Lot 2** : demande de devis depuis un article (nouveau contexte `article`,
  sans migration ; pré-remplie avec les produits cités) ; la liste *Devis*
  montre les devis issus d'un article.
- **Lot 3** : « Nos conseils sur <marque> » sur la page marque, « Guides sur
  ce produit » sur la fiche produit, bloc d'accueil « Derniers conseils »
  (automatique, avec un âge maximal pour ne pas afficher un blog abandonné).

## 8. Module et rôles (décidé le 01/12/2026 : dès le lot 1)

Module `blog` (« Conseils »), éteint par défaut.

Deux nouveaux rôles d'équipe, à côté des rôles existants (service client,
service commercial, préparateur, comptable — `features/user/staff.py`,
`admin-frontend/src/utils/staffAccess.ts`) :

| Rôle | Peut | Ne peut pas |
|---|---|---|
| **Rédacteur** (`writer`) | créer des articles, modifier ses brouillons et ceux renvoyés en brouillon, lier des produits et configurations, téléverser et choisir des images, soumettre à relecture, prévisualiser | publier, programmer, modifier ou supprimer un article publié, supprimer une image |
| **Responsable éditorial** (`editor`) | tout ce que fait le rédacteur, sur tous les articles ; relire, renvoyer en brouillon avec un commentaire, publier, programmer, dépublier, supprimer | réglages, prix, produits, utilisateurs |

L'administrateur (superuser) peut tout. Ce qu'il faut ouvrir pour ces
rôles, aujourd'hui réservé au superuser :
- la médiathèque en lecture et en téléversement (pas en suppression),
  limitée aux images des articles et des pages ;
- la recherche de produits et de configurations de l'admin, en lecture.

Chaque transition est enregistrée au journal d'audit. Le responsable reçoit
une notification dans l'admin quand un article est soumis, l'auteur quand
il est renvoyé en brouillon ou publié (notifications d'équipe existantes).

Limite actuelle : un compte n'a qu'un rôle. Un commercial qui veut aussi
écrire doit avoir un second compte, ou il faudra passer à plusieurs rôles
par compte (à décider si le cas se présente).

## 9. Découpage

Tailles : S ≤ 1 j, M 2 à 5 j, L > 5 j.

| Lot | Contenu | Taille |
|---|---|---|
| 0 | Prérequis : nettoyage nh3 à l'enregistrement (profite aussi aux pages, marques, configurations) ; vrai 404 en rendu serveur (déjà au plan §7, en parallèle du lot 1, obligatoire avant de dépublier en nombre) | S + M |
| 1 | Publier : modèle et migration, API, codes d'erreur, module, médiathèque, admin *Conseils*, pages vitrine, produits et configurations liés, navigation, SEO et plan du site ; rôles Rédacteur et Responsable éditorial, relecture (soumettre, renvoyer, publier), aperçu des brouillons, ouverture de la médiathèque et de la recherche produits, notifications ; tests sur base réelle | L (≈ 7 à 8 j) |
| 2 | Vendre : devis depuis un article, devis issus d'un article dans l'admin | S + M (≈ 2 j) |
| 3 | Faire vivre : blocs marque, produit et accueil, RSS, vues par article, contrôle quotidien (produits masqués, articles à relire, traductions en retard) avec une alerte hebdomadaire | M (≈ 4 à 5 j) |

Plus tard, à la demande : produit inséré dans le texte (M), recherche dans
les articles (M), vidéos YouTube (S), redirection des anciens slugs (S).
La newsletter est un chantier à part, inscrit au plan de travail.

## 10. Décisions (prises le 01/12/2026)

Toutes les recommandations ci-dessous sont retenues, sauf la 3 (les rôles
de rédaction arrivent dès le lot 1, §8) ; la 10 devient un chantier à
prévoir.


1. **Nom et adresse** : « Conseils », `/conseils` (parle à des pros) ;
   les actualités sont une rubrique, pas un flux à part.
2. **Rubriques** : guide, comparatif, actualité, cas client ; pas de tags
   au départ.
3. **Qui écrit** : ~~vous seul au départ~~ → rôles Rédacteur et
   Responsable éditorial dès le lot 1 (§8).
4. **Anglais** : facultatif par article, avec l'avis « français
   seulement » ; pas d'adresse par langue.
5. **Auteur et dates** : « L'équipe <boutique> » ; date visible sur les
   actualités, masquée sur les guides.
6. **Devis dans les articles** : oui, au lot 2 (le principal intérêt
   commercial).
7. **Produits liés** : choisis à la main, 12 au plus.
8. **Vidéos** : pas au lot 1.
9. **Bloc d'accueil** : seulement à partir d'au moins un article par mois.
10. **Newsletter** : hors de ce chantier ; chantier à prévoir (plan de
    travail).
11. **Historique des versions** : non, le journal d'audit suffit.

## 11. Risques

- Article dépublié qui répond 200 (soft 404) : lot 0.
- Texte collé depuis Word, non nettoyé : nh3 dès le lot 1.
- Image supprimée laissant un trou : `media_usages` étendu aux articles
  (et, au passage, aux traductions des pages, non couvertes aujourd'hui).
- Prix écrit dans le texte qui devient faux : consigne « jamais de prix
  dans le corps », les cartes portent le prix à jour.
- Produit archivé cité : déjà écarté par `by-ids`, signalé dans l'admin.
- Blog abandonné : module éteint par défaut, guides intemporels, bloc
  d'accueil avec âge maximal.
- Anglais non indexé, traductions en retard : avis « français seulement »,
  filtre « à revoir ».
- Plan du site : une erreur de l'API vide la liste sans alerte (existant).
- Médiathèque ouverte aux rédacteurs : téléversement seulement (pas de
  suppression), types et poids limités comme aujourd'hui ; une image
  téléversée par erreur reste à nettoyer par l'administrateur.
- Rédacteur qui modifie un article publié : refusé par le serveur (il doit
  passer par le responsable), pas seulement masqué dans l'écran.

## 12. Hors code

- Choisir les 5 à 10 premiers sujets (questions que posent les clients).
- Écrire, relire, choisir les couvertures ; rythme réaliste.
- Fixer la consigne de rédaction (pas de prix dans le texte, liens vers les
  produits par les blocs).

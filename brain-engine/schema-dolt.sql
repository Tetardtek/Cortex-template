-- schema-dolt.sql — la déclaration des tables de la base vivante.
--
-- ⚠️  GÉNÉRÉ par scripts/dolt-schema-gen.sh — ne pas éditer à la main.
--     Modifier la base, puis régénérer. Éditer ici ferait diverger la
--     déclaration de ce qu'elle décrit, ce que tout ce chantier combat.
--
-- Les six VUES ne sont pas ici : elles vivent dans views-dolt.sql, écrites
-- à la main parce qu'elles portent leur raisonnement. Une source chacun.
--
-- Les défauts d'enum sont réécrits en littéral : dolt les rend en index
-- numérique (DEFAULT '1' pour 'open'), et ce défaut survit à la 2.3.2.
--
-- Vérifié par rechargement réel dans un dépôt Dolt jetable avant écriture.

SET FOREIGN_KEY_CHECKS=0;
SET UNIQUE_CHECKS=0;
DROP TABLE IF EXISTS `agents`;
CREATE TABLE `agents` (
  `id` varchar(128) NOT NULL,
  `name` varchar(255) NOT NULL,
  `type` varchar(64),
  `context_tier` enum('always','hot','warm','cold') DEFAULT 'cold',
  `domain` json,
  `status` enum('active','stable','draft','deprecated') DEFAULT 'active',
  `scope` varchar(64),
  `owner` varchar(64) DEFAULT 'human',
  `lifecycle` varchar(64),
  `read_mode` varchar(64),
  `triggers` json,
  `receives_from` json,
  `sends_to` json,
  `zone_access` json,
  `signals` json,
  `description` text,
  `created_at` datetime NOT NULL,
  `updated_at` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `chantiers`;
CREATE TABLE `chantiers` (
  `id` varchar(64) NOT NULL,
  `title` varchar(255) NOT NULL,
  `status` enum('proposed','active','paused','resolved','abandoned') NOT NULL DEFAULT 'proposed',
  `project` varchar(32) NOT NULL DEFAULT 'brain',
  `description` text,
  `resolved_by` json,
  `created_at` datetime NOT NULL,
  `updated_at` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `claim_fermetures`;
CREATE TABLE `claim_fermetures` (
  `sess_id` varchar(128) NOT NULL,
  `par` varchar(128),
  `geste` char(32) NOT NULL,
  `quand` datetime NOT NULL,
  PRIMARY KEY (`sess_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `claims`;
CREATE TABLE `claims` (
  `sess_id` varchar(128) NOT NULL,
  `type` varchar(64) NOT NULL,
  `scope` varchar(512) NOT NULL,
  `status` enum('open','closed','stale','paused','waiting_human','failed') NOT NULL DEFAULT 'open',
  `opened_at` datetime NOT NULL,
  `closed_at` datetime,
  `handoff_level` enum('NO','SEMI','SEMI+','FULL'),
  `story_angle` text,
  `health_score` double,
  `context_at_close` int,
  `cold_start_kpi_pass` tinyint,
  `ttl_hours` int DEFAULT '4',
  `expires_at` datetime,
  `instance` varchar(128),
  `parent_sess` varchar(128),
  `satellite_type` varchar(64),
  `satellite_level` varchar(64),
  `theme_branch` varchar(128),
  `zone` varchar(64),
  `mode` varchar(64),
  `result_status` varchar(64),
  `result_json` text,
  `workflow` varchar(128),
  `workflow_step` int,
  `project` varchar(128),
  `result` varchar(64),
  `duration_min` int,
  `energy` varchar(16),
  `intention` varchar(128),
  `tags` varchar(512),
  `deliverables` text,
  `agent_session` text,
  `client` varchar(32),
  PRIMARY KEY (`sess_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `claims_archive`;
CREATE TABLE `claims_archive` (
  `sess_id` varchar(128) NOT NULL,
  `type` varchar(64) NOT NULL,
  `scope` varchar(512) NOT NULL,
  `status` enum('open','closed','stale','paused','waiting_human','failed') NOT NULL DEFAULT 'open',
  `opened_at` datetime NOT NULL,
  `closed_at` datetime,
  `handoff_level` enum('NO','SEMI','SEMI+','FULL'),
  `story_angle` text,
  `health_score` double,
  `context_at_close` int,
  `cold_start_kpi_pass` tinyint,
  `ttl_hours` int DEFAULT '4',
  `expires_at` datetime,
  `instance` varchar(128),
  `parent_sess` varchar(128),
  `satellite_type` varchar(64),
  `satellite_level` varchar(64),
  `theme_branch` varchar(128),
  `zone` varchar(64),
  `mode` varchar(64),
  `result_status` varchar(64),
  `result_json` text,
  `workflow` varchar(128),
  `workflow_step` int,
  `project` varchar(128),
  `result` varchar(64),
  `duration_min` int,
  `energy` varchar(16),
  `intention` varchar(128),
  `tags` varchar(512),
  `deliverables` text,
  `agent_session` text,
  `archived_at` datetime NOT NULL,
  `client` varchar(32),
  PRIMARY KEY (`sess_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `decisions`;
CREATE TABLE `decisions` (
  `id` varchar(64) NOT NULL,
  `title` varchar(255) NOT NULL,
  `status` enum('proposed','accepted','deprecated','superseded') NOT NULL DEFAULT 'proposed',
  `scope` varchar(64),
  `date` date,
  `deciders` json,
  `depends_on` json,
  `tags` json,
  `session` json,
  `filename` varchar(255),
  `description` text,
  `created_at` datetime NOT NULL,
  `updated_at` datetime NOT NULL,
  `project` varchar(32) NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `demandes`;
CREATE TABLE `demandes` (
  `id` int NOT NULL AUTO_INCREMENT,
  `commande` text NOT NULL,
  `dossier` varchar(512) NOT NULL,
  `pourquoi` varchar(500) NOT NULL,
  `par` varchar(128) NOT NULL,
  `etat` enum('ouverte','lancee','reussie','echouee','refusee','retiree') NOT NULL DEFAULT 'ouverte',
  `surveiller` tinyint NOT NULL DEFAULT '0',
  `code` int,
  `sortie` text,
  `lancee_par` varchar(128),
  `decidee_par` varchar(128),
  `mot` varchar(500),
  `creee_le` datetime NOT NULL,
  `lancee_le` datetime,
  `finie_le` datetime,
  `pr` varchar(110),
  `fiche` varchar(20),
  `detail` text,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `embedding_hits`;
CREATE TABLE `embedding_hits` (
  `chunk_id` varchar(255) NOT NULL,
  `hit_count` int NOT NULL DEFAULT '0',
  `last_queried_at` datetime,
  PRIMARY KEY (`chunk_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `embeddings`;
CREATE TABLE `embeddings` (
  `chunk_id` varchar(255) NOT NULL,
  `filepath` varchar(512) NOT NULL,
  `title` varchar(512),
  `chunk_text` longtext NOT NULL,
  `vector` varbinary(4096),
  `model` varchar(128),
  `indexed` tinyint DEFAULT '0',
  `scope` varchar(32) NOT NULL DEFAULT 'work',
  `created_at` datetime NOT NULL,
  `updated_at` datetime NOT NULL,
  `last_queried_at` datetime,
  `hit_count` int DEFAULT '0',
  `permanent` tinyint DEFAULT '0',
  `x` double,
  `y` double,
  `z` double,
  `content_hash` char(64),
  PRIMARY KEY (`chunk_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `epingles`;
CREATE TABLE `epingles` (
  `id` int NOT NULL AUTO_INCREMENT,
  `fiche` varchar(64) NOT NULL,
  `cible` varchar(64) NOT NULL,
  `rang` int NOT NULL DEFAULT '0',
  `par` varchar(128),
  `quand` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `fiche_cible` (`fiche`,`cible`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `file_activites`;
CREATE TABLE `file_activites` (
  `id` int NOT NULL AUTO_INCREMENT,
  `entree_id` int NOT NULL,
  `texte` varchar(200) NOT NULL,
  `par` varchar(128) NOT NULL,
  `quand` datetime NOT NULL,
  PRIMARY KEY (`id`),
  KEY `entree_quand` (`entree_id`,`quand`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `file_entrees`;
CREATE TABLE `file_entrees` (
  `id` int NOT NULL AUTO_INCREMENT,
  `titre` varchar(255) NOT NULL,
  `chantier` varchar(64) NOT NULL,
  `fiche` varchar(64),
  `lien` varchar(255),
  `machine` varchar(64),
  `rang` int NOT NULL DEFAULT '0',
  `lourde` tinyint NOT NULL DEFAULT '0',
  `etat` enum('a_venir','prise','garee','faite','retiree') NOT NULL DEFAULT 'a_venir',
  `prise_par` varchar(128),
  `creee_par` varchar(128) NOT NULL,
  `creee_le` datetime NOT NULL,
  `prise_le` datetime,
  `close_le` datetime,
  `proposee_a` varchar(128),
  `proposee_le` datetime,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `file_executants`;
CREATE TABLE `file_executants` (
  `id` int NOT NULL AUTO_INCREMENT,
  `entree_id` int NOT NULL,
  `claim` varchar(128) NOT NULL,
  `depuis` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `entree_claim` (`entree_id`,`claim`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `file_invitations`;
CREATE TABLE `file_invitations` (
  `id` int NOT NULL AUTO_INCREMENT,
  `entree_id` int NOT NULL,
  `session` varchar(128) NOT NULL,
  `tenant` varchar(128) NOT NULL,
  `par` varchar(128) NOT NULL,
  `mot` varchar(200),
  `quand` datetime NOT NULL,
  `claim` varchar(128),
  `accepte_le` datetime,
  PRIMARY KEY (`id`),
  UNIQUE KEY `entree_session` (`entree_id`,`session`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `file_propositions`;
CREATE TABLE `file_propositions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `genre` enum('ordre','bascule','retrait','garer','reprendre') NOT NULL,
  `entree_id` int,
  `machine` varchar(64),
  `ordre` varchar(1024),
  `par` varchar(128) NOT NULL,
  `etat` enum('ouverte','acceptee','refusee') NOT NULL DEFAULT 'ouverte',
  `decidee_par` varchar(128),
  `creee_le` datetime NOT NULL,
  `decidee_le` datetime,
  `ordre_applique` varchar(1024),
  `chantier` varchar(64),
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `gardes`;
CREATE TABLE `gardes` (
  `machine` varchar(128) NOT NULL,
  `chemin` varchar(512) NOT NULL,
  `pourquoi` varchar(500) NOT NULL,
  `par` varchar(128) NOT NULL,
  `posee_le` datetime NOT NULL,
  `expire_le` datetime,
  PRIMARY KEY (`machine`,`chemin`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `handoffs`;
CREATE TABLE `handoffs` (
  `filename` varchar(255) NOT NULL,
  `type` varchar(64),
  `projet` varchar(128),
  `status` enum('active','consumed','archived') NOT NULL DEFAULT 'active',
  `from_sess` varchar(128),
  `consumed_by` varchar(128),
  `created_at` datetime NOT NULL,
  `consumed_at` datetime,
  PRIMARY KEY (`filename`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `handoffs_archive`;
CREATE TABLE `handoffs_archive` (
  `filename` varchar(255) NOT NULL,
  `type` varchar(64),
  `projet` varchar(128),
  `status` enum('active','consumed','archived') NOT NULL DEFAULT 'active',
  `from_sess` varchar(128),
  `consumed_by` varchar(128),
  `created_at` datetime NOT NULL,
  `consumed_at` datetime,
  `archived_at` datetime NOT NULL,
  PRIMARY KEY (`filename`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `intention_edges`;
CREATE TABLE `intention_edges` (
  `source_id` varchar(128) NOT NULL,
  `target_id` varchar(128) NOT NULL,
  `relation` enum('blocks','depends_on') NOT NULL,
  PRIMARY KEY (`source_id`,`target_id`,`relation`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `intention_sessions`;
CREATE TABLE `intention_sessions` (
  `intention_id` varchar(128) NOT NULL,
  `sess_id` varchar(128) NOT NULL,
  `linked_at` datetime NOT NULL,
  PRIMARY KEY (`intention_id`,`sess_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `intention_tags`;
CREATE TABLE `intention_tags` (
  `intention_id` varchar(128) NOT NULL,
  `tag` varchar(64) NOT NULL,
  PRIMARY KEY (`intention_id`,`tag`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `intentions`;
CREATE TABLE `intentions` (
  `id` varchar(128) NOT NULL,
  `title` varchar(255) NOT NULL,
  `status` enum('identified','active','stasis','done','archived') NOT NULL,
  `project` varchar(128),
  `domain` varchar(64),
  `scope` varchar(64),
  `priority` enum('high','medium','low','none') DEFAULT 'medium',
  `brief` text,
  `next_step` text,
  `stasis_reason` text,
  `tenant` varchar(128),
  `ttl_days` int DEFAULT '60',
  `front` tinyint DEFAULT '0',
  `front_order` int,
  `agents` json,
  `adrs` json,
  `total_sessions` int DEFAULT '0',
  `total_duration` int DEFAULT '0',
  `last_touched` datetime,
  `created_at` datetime NOT NULL,
  `updated_at` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `locks`;
CREATE TABLE `locks` (
  `id` int NOT NULL AUTO_INCREMENT,
  `filepath` varchar(512) NOT NULL,
  `holder` varchar(128) NOT NULL,
  `claimed_at` datetime NOT NULL,
  `expires_at` datetime NOT NULL,
  `ttl_min` int NOT NULL DEFAULT '60',
  PRIMARY KEY (`id`),
  UNIQUE KEY `filepath` (`filepath`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `projects`;
CREATE TABLE `projects` (
  `id` varchar(128) NOT NULL,
  `title` varchar(255) NOT NULL,
  `status` enum('planned','cadrage','dev','active','prod','pause','archived') NOT NULL,
  `deploy` varchar(128),
  `stack` json,
  `url_prod` varchar(255),
  `repo` varchar(255),
  `tenant` varchar(128),
  `description` text,
  `created_at` datetime NOT NULL,
  `updated_at` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `questions`;
CREATE TABLE `questions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `formulaire` int NOT NULL,
  `rang` int NOT NULL,
  `fiche` varchar(32) NOT NULL,
  `point` varchar(64),
  `entete` varchar(12) NOT NULL,
  `question` text NOT NULL,
  `multiple` tinyint NOT NULL DEFAULT '0',
  `options` text NOT NULL,
  `contexte_code` text NOT NULL,
  `contexte_donnees` text NOT NULL,
  `contexte_tranche` text NOT NULL,
  `premisse_verifiee` tinyint NOT NULL DEFAULT '0',
  `image` varchar(64),
  `etat` enum('ouverte','repondue','retiree') NOT NULL DEFAULT 'ouverte',
  `choix` varchar(64),
  `libre` text,
  `repondue_par` varchar(128),
  `repondue_le` datetime,
  `reportee_le` datetime,
  `retiree_le` datetime,
  PRIMARY KEY (`id`),
  KEY `formulaire` (`formulaire`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `questions_brouillons`;
CREATE TABLE `questions_brouillons` (
  `id` int NOT NULL AUTO_INCREMENT,
  `par` varchar(128) NOT NULL,
  `projet` varchar(128),
  `version` int NOT NULL,
  `etat` varchar(16) NOT NULL,
  `geste` char(32) NOT NULL,
  `cree_le` datetime NOT NULL,
  `change_le` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `questions_brouillons_invitations`;
CREATE TABLE `questions_brouillons_invitations` (
  `id` int NOT NULL AUTO_INCREMENT,
  `brouillon` int NOT NULL,
  `claim` varchar(128) NOT NULL,
  `claim_actif` varchar(128),
  `par` varchar(128) NOT NULL,
  `quand` datetime NOT NULL,
  `retiree_le` datetime,
  PRIMARY KEY (`id`),
  UNIQUE KEY `brouillon_claim_actif` (`brouillon`,`claim_actif`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `questions_brouillons_notes`;
CREATE TABLE `questions_brouillons_notes` (
  `id` int NOT NULL AUTO_INCREMENT,
  `brouillon` int NOT NULL,
  `version` int NOT NULL,
  `claim` varchar(128) NOT NULL,
  `invitation` int NOT NULL,
  `genre` varchar(16) NOT NULL,
  `texte` text,
  `quand` datetime NOT NULL,
  PRIMARY KEY (`id`),
  KEY `brouillon_version` (`brouillon`,`version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `questions_brouillons_remplacements`;
CREATE TABLE `questions_brouillons_remplacements` (
  `id` int NOT NULL AUTO_INCREMENT,
  `note` int NOT NULL,
  `brouillon` int NOT NULL,
  `version` int NOT NULL,
  `rang` int NOT NULL,
  `contenu` longtext NOT NULL,
  `sort` varchar(16) NOT NULL,
  `motif` varchar(500),
  `quand` datetime NOT NULL,
  `tranchee_le` datetime,
  PRIMARY KEY (`id`),
  UNIQUE KEY `note` (`note`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `questions_brouillons_versions`;
CREATE TABLE `questions_brouillons_versions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `brouillon` int NOT NULL,
  `version` int NOT NULL,
  `contenu` longtext NOT NULL,
  `pese` varchar(255) NOT NULL,
  `empreinte` char(64) NOT NULL,
  `par` varchar(128) NOT NULL,
  `quand` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `brouillon_version` (`brouillon`,`version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `questions_formulaires`;
CREATE TABLE `questions_formulaires` (
  `id` int NOT NULL AUTO_INCREMENT,
  `par` varchar(128) NOT NULL,
  `projet` varchar(128),
  `creee_le` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `questions_poses`;
CREATE TABLE `questions_poses` (
  `id` int NOT NULL AUTO_INCREMENT,
  `formulaire` int NOT NULL,
  `brouillon` int,
  `version` int,
  `pese` varchar(255) NOT NULL,
  `par` varchar(128) NOT NULL,
  `quand` datetime NOT NULL,
  `relectures` text,
  PRIMARY KEY (`id`),
  UNIQUE KEY `brouillon` (`brouillon`),
  UNIQUE KEY `formulaire` (`formulaire`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `sessions`;
CREATE TABLE `sessions` (
  `sess_id` varchar(128) NOT NULL,
  `date` varchar(32) NOT NULL,
  `type` varchar(64),
  `mode` varchar(64),
  `handoff_level` varchar(16),
  `tokens_used` int,
  `context_peak_pct` int,
  `context_at_close` int,
  `duration_min` int,
  `commits` int,
  `todos_closed` int,
  `saturation_flag` tinyint,
  `health_score` double,
  `cold_start_kpi_pass` tinyint,
  `notes` text,
  PRIMARY KEY (`sess_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `sessions_archive`;
CREATE TABLE `sessions_archive` (
  `sess_id` varchar(128) NOT NULL,
  `date` varchar(32) NOT NULL,
  `type` varchar(64),
  `mode` varchar(64),
  `handoff_level` varchar(16),
  `tokens_used` int,
  `context_peak_pct` int,
  `context_at_close` int,
  `duration_min` int,
  `commits` int,
  `todos_closed` int,
  `saturation_flag` tinyint,
  `health_score` double,
  `cold_start_kpi_pass` tinyint,
  `notes` text,
  `archived_at` datetime NOT NULL,
  PRIMARY KEY (`sess_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `signal_cles`;
CREATE TABLE `signal_cles` (
  `cle` char(64) NOT NULL,
  `sig_id` varchar(128) NOT NULL,
  `contenu` char(64) NOT NULL,
  `geste` char(32) NOT NULL,
  `quand` datetime NOT NULL,
  PRIMARY KEY (`cle`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `signal_etats`;
CREATE TABLE `signal_etats` (
  `id` int NOT NULL AUTO_INCREMENT,
  `sig_id` varchar(128) NOT NULL,
  `etat` enum('vu','en_cours','traite') NOT NULL,
  `par` varchar(128) NOT NULL,
  `lien` varchar(255),
  `quand` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `sig_etat_par` (`sig_id`,`etat`,`par`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `signals`;
CREATE TABLE `signals` (
  `sig_id` varchar(128) NOT NULL,
  `from_sess` varchar(128),
  `to_sess` varchar(128) NOT NULL,
  `type` enum('READY_FOR_REVIEW','REVIEWED','BLOCKED_ON','HANDOFF','CHECKPOINT','INFO') NOT NULL,
  `projet` varchar(128),
  `payload` text,
  `state` enum('pending','delivered','archived') NOT NULL DEFAULT 'pending',
  `created_at` datetime NOT NULL,
  `delivered_at` datetime,
  PRIMARY KEY (`sig_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
DROP TABLE IF EXISTS `signals_archive`;
CREATE TABLE `signals_archive` (
  `sig_id` varchar(128) NOT NULL,
  `from_sess` varchar(128),
  `to_sess` varchar(128) NOT NULL,
  `type` enum('READY_FOR_REVIEW','REVIEWED','BLOCKED_ON','HANDOFF','CHECKPOINT','INFO') NOT NULL,
  `projet` varchar(128),
  `payload` text,
  `state` enum('pending','delivered','archived') NOT NULL DEFAULT 'pending',
  `created_at` datetime NOT NULL,
  `delivered_at` datetime,
  `archived_at` datetime NOT NULL,
  PRIMARY KEY (`sig_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

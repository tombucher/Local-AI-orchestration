export type Horizon = 'jour' | 'deux_jours' | 'semaine';
export type ReponseAssistant = 'oui' | 'autre_chose' | 'pas_en_ce_moment' | 'pas_aujourdhui';
export type Bilan = 'fait' | 'en_partie' | 'pas_fait';

export interface JourneeAssistant {
  id: number;
  jour: string;
  horizon: Horizon;
  texte: string | null;
  pris: string[];
  organisation: string;
  temps_libre_min: number;
  envie: string | null;
  contraintes: string[];
  lue_par_le_modele: boolean;
}

/** Un document que l'IA rédige ou a rédigé, suivi dans la conversation */
export interface DocumentPrepare {
  tache_id: number;
  titre: string;
  statut: string;
  /** Ce qu'il reste à compléter, et les additions encore fausses */
  points: string[];
  erreurs: string[];
  /** Explications que ses fichiers ne confirment pas : retirées, ou à relire */
  retires?: string[];
  a_verifier?: string[];
}

export interface PropositionAssistant {
  id: number;
  project_id: number;
  projet: string;
  espace: string | null;
  raison: string | null;
  geste: string | null;
  duree: string | null;
  duree_corrigee_min: number;
  qui: 'toi' | 'ia' | null;
  tache_id: number | null;
  ia_peut_preparer: string | null;
  source: 'modele' | 'regle';
  reponse: ReponseAssistant | 'sans_suite' | null;
  tache_preparee_id: number | null;
  /** Où est rangé ce que l'IA a préparé (chemin sur le Mac ou onglet Production) */
  ou_trouver?: string | null;
  documents?: DocumentPrepare[];
  /** Avant « Vas-y » : les documents qui seront écrits */
  a_ecrire?: string[];
  bilan: Bilan | null;
}

/** Un lien vers un projet ou une tâche, avec son état du moment */
export interface Repere {
  type: 'projet' | 'tache';
  id: number;
  titre: string;
  projet: string;
  etat: string;
  /** L'outil y travaille en ce moment */
  actif: boolean;
}

export interface EnCeMoment {
  en_cours: Repere[];
  a_voir: Repere[];
  propositions: Repere[];
}

export interface MessageAssistant {
  role: 'tom' | 'assistant';
  texte: string;
  at: string | null;
  proposition: PropositionAssistant | null;
  action: PropositionAssistant | null;
  /** « Refaire avec ta réponse » : un travail déjà préparé, à reprendre */
  refaire?: { tache_id: number; titre: string; statut: string } | null;
  /** Les projets et tâches dont on parle */
  liens?: Repere[];
}

export interface CreneauAInscrire {
  jour: string;
  date: string | null;
  debut: string;
  fin: string;
  quoi: string;
}

/** Le pont avec l'app Calendrier du Mac (mac/atelier, lancé par atelier.command) */
export interface CalendrierDuMac {
  etat: 'inactif' | 'injoignable' | 'a_demander' | 'refuse' | 'autorise';
  a_inscrire: CreneauAInscrire[];
}

export interface Aujourdhui {
  journee: JourneeAssistant | null;
  proposition: PropositionAssistant | null;
  acceptee: PropositionAssistant | null;
  bilan_a_faire: PropositionAssistant | null;
  fin: string | null;
  correction: number;
  modele_disponible: boolean;
  fil: MessageAssistant[];
  ouverture: string;
  calendrier: CalendrierDuMac;
}

export interface ReponseRetenue {
  reponse: ReponseAssistant;
  contrainte: string | null;
  proposition: PropositionAssistant | null;
  fin: string | null;
}

export const HORIZONS: { valeur: Horizon; libelle: string }[] = [
  { valeur: 'jour', libelle: "Aujourd'hui" },
  { valeur: 'deux_jours', libelle: 'Deux jours' },
  { valeur: 'semaine', libelle: 'La semaine' },
];

/** « 45 min », « 1 h », « 3 h 30 » */
export const enHeures = (minutes: number) => {
  if (minutes < 60) return `${minutes} min`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? `${h} h ${String(m).padStart(2, '0')}` : `${h} h`;
};

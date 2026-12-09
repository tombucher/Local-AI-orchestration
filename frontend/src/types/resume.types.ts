/** Résumé d'un projet écrit par le modèle local (lot 1 de l'assistant du matin) */
export interface ContenuResume {
  etat: string;
  blocage: string | null;
  prochain_geste: string;
  tache_id: number | null;
  duree: '15 min' | '1 h' | 'demi-journée';
  qui: 'toi' | 'ia';
  ia_peut_preparer: string | null;
  manques: string[];
  question: string | null;
}

export interface ResumeProjet {
  project_id: number;
  project_name: string;
  space: string | null;
  a_une_fiche: boolean;
  contenu: ContenuResume | null;
  modele: string | null;
  duree_s: number | null;
  erreur: string | null;
  updated_at: string | null;
  en_cours: boolean;
}

export interface PropositionPrecision {
  actuelle: string;
  proposee: string;
  mode: 'modele' | 'ajout';
}

export interface PrecisionAppliquee {
  description: string;
  previous: string;
  unchanged: boolean;
  fiche_ecrite: boolean;
}

export type Portee = 'actualites' | 'visuelle' | 'financements' | 'culturelle';

export interface VeilleCafe {
  id: number;
  nom: string;
  portee: Portee | string;
  jour: number | null;
  actif: boolean;
  mots_cles: string[];
  description: string | null;
  prochain_passage: string | null;
  en_preparation: boolean;
}

export interface ModeleCafe {
  cle: string;
  nom: string;
  jour: number;
  description: string;
  actif: boolean;
}

export interface Trouvaille {
  id: number;
  titre: string;
  url: string | null;
  resume: string | null;
  image: string | null;
  veille: string;
  pertinence: number;
}

/** Une trouvaille de la veille d'un projet, remontée au café */
export interface TrouvailleDeProjet extends Trouvaille {
  project_id: number;
  projet: string;
  jours_sans_activite: number;
}

export interface Cafe {
  jour: number;
  date: string;
  veilles_du_jour: VeilleCafe[];
  trouvailles: Trouvaille[];
  pour_tes_projets: TrouvailleDeProjet[];
  veilles: VeilleCafe[];
  modeles: ModeleCafe[];
}

export interface IdeeDuJour {
  texte: string;
  projet_id: number | null;
  projet: string | null;
}

export const JOURS = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche'];
export const PORTEES: { valeur: Portee; libelle: string }[] = [
  { valeur: 'actualites', libelle: 'Actualités' },
  { valeur: 'visuelle', libelle: 'Visuelle (images)' },
  { valeur: 'financements', libelle: 'Financements' },
  { valeur: 'culturelle', libelle: 'Culturelle (lieux, festivals)' },
];

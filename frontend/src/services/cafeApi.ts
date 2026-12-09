import api from './api';
import { Cafe, IdeeDuJour, Portee, VeilleCafe } from '../types/cafe.types';

export const cafeApi = {
  lire: async (): Promise<Cafe> => (await api.get<Cafe>('/cafe')).data,

  /** À part : le modèle rapide prend quelques secondes */
  idees: async (): Promise<IdeeDuJour[]> => (await api.get<IdeeDuJour[]>('/cafe/idees')).data,

  activerModele: async (cle: string): Promise<VeilleCafe> =>
    (await api.post<VeilleCafe>(`/cafe/modeles/${cle}`)).data,

  creer: async (v: { nom: string; portee: Portee; mots_cles: string; jour: number; description?: string }): Promise<VeilleCafe> =>
    (await api.post<VeilleCafe>('/cafe/veilles', v)).data,

  /** Jour, marche/arrêt, ou tout le reste : nom, portée, mots-clés, description */
  changer: async (id: number, changement: {
    jour?: number; actif?: boolean; nom?: string; portee?: Portee; mots_cles?: string; description?: string;
  }): Promise<VeilleCafe> =>
    (await api.patch<VeilleCafe>(`/cafe/veilles/${id}`, changement)).data,
};

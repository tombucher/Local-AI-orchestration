import api from './api';
import { Cafe, IdeeDuJour, Portee, VeilleCafe } from '../types/cafe.types';

export const cafeApi = {
  lire: async (): Promise<Cafe> => (await api.get<Cafe>('/cafe')).data,

  /** À part : le modèle rapide prend quelques secondes */
  idees: async (): Promise<IdeeDuJour[]> => (await api.get<IdeeDuJour[]>('/cafe/idees')).data,

  /** « Pas utile », avec la raison s'il la donne : la veille la lira */
  ecarter: async (id: number, raison?: string): Promise<void> => {
    await api.post(`/cafe/trouvailles/${id}/ecarter`, { raison: raison || null });
  },

  /** « Prépare-moi une note » : une tâche dans le projet ; la génération se lance à part */
  preparer: async (id: number): Promise<{ tache_id: number; titre: string; statut: string }> =>
    (await api.post(`/cafe/trouvailles/${id}/preparer`)).data,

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

import api from './api';
import { Aujourdhui, Bilan, EnCeMoment, Horizon, ReponseAssistant, ReponseRetenue } from '../types/assistant.types';

export const assistantApi = {
  aujourdhui: async (): Promise<Aujourdhui> => (await api.get<Aujourdhui>('/assistant/aujourdhui')).data,

  /** Où l'outil travaille, ce qu'il y a à voir, ce qu'il propose */
  reperes: async (): Promise<EnCeMoment> => (await api.get<EnCeMoment>('/assistant/reperes')).data,

  /** Ce que j'ai à faire, en texte libre : le modèle en tire le temps qui reste */
  journee: async (texte: string, horizon: Horizon): Promise<Aujourdhui> =>
    (await api.post<Aujourdhui>('/assistant/journee', { texte, horizon })).data,

  corriger: async (c: { temps_libre_min?: number; horizon?: Horizon }): Promise<Aujourdhui> =>
    (await api.patch<Aujourdhui>('/assistant/journee', c)).data,

  proposer: async (envie: string): Promise<Aujourdhui> =>
    (await api.post<Aujourdhui>('/assistant/proposer', { envie })).data,

  repondre: async (id: number, r: { reponse?: ReponseAssistant; texte?: string }): Promise<ReponseRetenue> =>
    (await api.post<ReponseRetenue>(`/assistant/propositions/${id}/repondre`, r)).data,

  /** Un tour de conversation : ce que j'écris, ou le bouton cliqué sous une proposition */
  parler: async (corps: { texte?: string; reponse?: ReponseAssistant | 'sans_suite'; proposition_id?: number }): Promise<Aujourdhui> =>
    (await api.post<Aujourdhui>('/assistant/parler', corps)).data,

  /** Revenir à un de mes messages : il est effacé avec tout ce qui suit */
  revenir: async (index: number, at: string | null): Promise<Aujourdhui> =>
    (await api.post<Aujourdhui>('/assistant/revenir', { index, at })).data,

  /** Ce que j'ai raconté va dans le calendrier « Atelier » du Mac */
  inscrire: async (): Promise<Aujourdhui> => (await api.post<Aujourdhui>('/assistant/calendrier/inscrire')).data,
  ignorerCalendrier: async (): Promise<Aujourdhui> => (await api.post<Aujourdhui>('/assistant/calendrier/ignorer')).data,

  /** « Vas-y » sous une action de l'IA */
  lancer: async (id: number): Promise<{ tache_id: number; titre: string; statut: string }> =>
    (await api.post(`/assistant/propositions/${id}/lancer`)).data,

  preparer: async (id: number): Promise<{ tache_id: number; titre: string; statut: string }> =>
    (await api.post(`/assistant/propositions/${id}/preparer`)).data,

  bilan: async (id: number, bilan: Bilan, duree_reelle_min?: number): Promise<Aujourdhui> =>
    (await api.post<Aujourdhui>(`/assistant/propositions/${id}/bilan`, { bilan, duree_reelle_min })).data,
};

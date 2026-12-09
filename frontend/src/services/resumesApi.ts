import api from './api';
import { PrecisionAppliquee, PropositionPrecision, ResumeProjet } from '../types/resume.types';

export const resumesApi = {
  lister: async (): Promise<ResumeProjet[]> => (await api.get<ResumeProjet[]>('/resumes')).data,

  refaire: async (projectId: number): Promise<ResumeProjet> =>
    (await api.post<ResumeProjet>(`/resumes/${projectId}/refaire`)).data,

  /** La description réécrite avec la réponse : rien n'est écrit */
  proposer: async (projectId: number, question: string, reponse: string): Promise<PropositionPrecision> =>
    (await api.post<PropositionPrecision>(`/resumes/${projectId}/precision/proposer`, { question, reponse })).data,

  /** Écrit la description acceptée dans l'outil et dans la fiche .md */
  appliquer: async (projectId: number, question: string, reponse: string, description: string): Promise<PrecisionAppliquee> =>
    (await api.post<PrecisionAppliquee>(`/resumes/${projectId}/precision/appliquer`, { question, reponse, description })).data,
};

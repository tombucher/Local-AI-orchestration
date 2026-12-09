/**
 * Résumés : ce que le modèle local retient de chaque projet en cours
 * (lot 1 de l'assistant du matin). On les relit pour juger s'ils sont justes ;
 * la question posée par chaque résumé complète la fiche, modification montrée
 * avant d'être écrite.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Bot, Check, Clock, Loader2, RefreshCw, User, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { Navbar } from '../components/Layout/Navbar';
import { Sidebar } from '../components/Layout/Sidebar';
import Loader from '../components/ui/Loader';
import { resumesApi } from '../services/resumesApi';
import { PropositionPrecision, ResumeProjet } from '../types/resume.types';

const dateCourte = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString('fr-FR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';

const paragraphes = (texte: string) => texte.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);

/** Ce que la réponse change : paragraphes retirés (barrés) puis la nouvelle version, ajouts surlignés */
const paragraphesChanges = (avant: string, apres: string) => {
  const anciens = paragraphes(avant);
  const nouveaux = paragraphes(apres);
  return [
    ...anciens.filter((p) => !nouveaux.includes(p)).map((texte) => ({ texte, etat: 'retire' as const })),
    ...nouveaux.map((texte) => ({ texte, etat: anciens.includes(texte) ? ('garde' as const) : ('ajoute' as const) })),
  ];
};

const Question = ({ resume, onEcrit }: { resume: ResumeProjet; onEcrit: () => void }) => {
  const question = resume.contenu?.question ?? '';
  const [reponse, setReponse] = useState('');
  const [proposition, setProposition] = useState<PropositionPrecision | null>(null);
  const [texte, setTexte] = useState('');
  const [attente, setAttente] = useState<'proposer' | 'ecrire' | null>(null);

  const proposer = async () => {
    setAttente('proposer');
    try {
      const p = await resumesApi.proposer(resume.project_id, question, reponse);
      setProposition(p);
      setTexte(p.proposee);
    } catch {
      // l'intercepteur affiche déjà l'erreur
    } finally {
      setAttente(null);
    }
  };

  const ecrire = async () => {
    setAttente('ecrire');
    try {
      const r = await resumesApi.appliquer(resume.project_id, question, reponse, texte);
      toast.success(r.fiche_ecrite ? 'Description et fiche .md mises à jour' : 'Description mise à jour');
      setProposition(null);
      setReponse('');
      onEcrit();
    } catch {
      // idem
    } finally {
      setAttente(null);
    }
  };

  if (!question) return null;
  return (
    <div className="mt-4 border-t border-ink-line pt-3">
      <p className="kicker mb-1">La question</p>
      <p className="text-ink">{question}</p>
      {!proposition ? (
        <div className="mt-2 flex gap-2">
          <input
            value={reponse}
            onChange={(e) => setReponse(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && reponse.trim() && proposer()}
            placeholder="Ta réponse, en une phrase"
            className="flex-1 px-3 py-2 border border-ink-line bg-paper text-sm focus:border-accent focus:outline-none"
          />
          <button
            onClick={proposer}
            disabled={!reponse.trim() || attente !== null}
            className="px-3 py-2 text-sm border border-ink-line hover:border-accent hover:text-accent disabled:opacity-40 inline-flex items-center gap-1.5"
          >
            {attente === 'proposer' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Voir la modification
          </button>
        </div>
      ) : (
        <div className="mt-3">
          <p className="text-xs text-ink-faint mb-1">
            {proposition.mode === 'modele'
              ? 'Description réécrite avec ta réponse : barré, ce qui disparaît ; surligné, la nouvelle version. Tu peux retoucher le texte avant de l\'écrire.'
              : 'Le modèle n\'a pas pu réécrire la description : ta réponse est ajoutée à la fin.'}
          </p>
          <div className="text-sm text-ink-soft space-y-2 mb-2">
            {paragraphesChanges(proposition.actuelle, texte).map((p, i) => (
              <p
                key={i}
                className={
                  p.etat === 'retire'
                    ? 'line-through text-ink-faint border-l-2 border-ink-line pl-2'
                    : p.etat === 'ajoute' ? 'bg-accent/10 border-l-2 border-accent pl-2 text-ink' : ''
                }
              >
                {p.texte}
              </p>
            ))}
          </div>
          <textarea
            value={texte}
            onChange={(e) => setTexte(e.target.value)}
            rows={Math.min(14, texte.split('\n').length + 2)}
            className="w-full px-3 py-2 border border-ink-line bg-paper text-sm font-mono focus:border-accent focus:outline-none"
          />
          <div className="mt-2 flex gap-2">
            <button
              onClick={ecrire}
              disabled={!texte.trim() || attente !== null}
              className="px-3 py-2 text-sm bg-ink text-paper hover:bg-accent disabled:opacity-40 inline-flex items-center gap-1.5"
            >
              {attente === 'ecrire' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />}
              {resume.a_une_fiche ? 'Écrire dans la description et la fiche' : 'Écrire dans la description'}
            </button>
            <button
              onClick={() => setProposition(null)}
              disabled={attente !== null}
              className="px-3 py-2 text-sm border border-ink-line hover:text-ink text-ink-soft inline-flex items-center gap-1.5"
            >
              <X className="w-3.5 h-3.5" /> Annuler
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

const Carte = ({ resume, onRefaire, onEcrit }: { resume: ResumeProjet; onRefaire: () => void; onEcrit: () => void }) => {
  const c = resume.contenu;
  return (
    <article className="bg-paper-card border border-ink-line shadow-card p-5">
      <header className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          {resume.space && <p className="kicker">{resume.space}</p>}
          <h2 className="font-display text-2xl text-ink leading-tight">
            <Link to={`/projects/${resume.project_id}`} className="hover:text-accent">{resume.project_name}</Link>
          </h2>
        </div>
        <button
          onClick={onRefaire}
          disabled={resume.en_cours}
          title="Refaire ce résumé maintenant"
          className="shrink-0 inline-flex items-center gap-1.5 text-xs text-ink-soft hover:text-accent disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${resume.en_cours ? 'animate-spin' : ''}`} />
          {resume.en_cours ? 'En cours…' : 'Refaire'}
        </button>
      </header>

      {!c ? (
        <p className="mt-3 text-sm text-ink-faint">
          {resume.en_cours ? 'Le modèle lit le projet…' : 'Pas encore de résumé : il sera écrit dès que la machine sera libre.'}
        </p>
      ) : (
        <>
          <p className="mt-3 text-ink">{c.etat}</p>
          {c.blocage && (
            <p className="mt-2 text-sm text-warning flex gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" /> {c.blocage}
            </p>
          )}

          <div className="mt-4">
            <p className="kicker mb-1">Prochain geste</p>
            <p className="text-ink">{c.prochain_geste}</p>
            <p className="mt-1.5 flex flex-wrap items-center gap-2 text-xs">
              <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-ink-line"><Clock className="w-3 h-3" /> {c.duree}</span>
              <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-ink-line">
                {c.qui === 'ia' ? <><Bot className="w-3 h-3" /> l'IA peut le faire</> : <><User className="w-3 h-3" /> pour toi</>}
              </span>
              {c.tache_id && (
                <Link to={`/tasks/${c.tache_id}`} className="text-accent hover:underline">tâche #{c.tache_id}</Link>
              )}
            </p>
          </div>

          {c.ia_peut_preparer && (
            <p className="mt-3 text-sm text-ink-soft"><span className="text-ink-faint">L'IA peut préparer : </span>{c.ia_peut_preparer}</p>
          )}

          {c.manques.length > 0 && (
            <div className="mt-3">
              <p className="kicker mb-1">Ce qui manque dans la fiche</p>
              <ul className="list-disc pl-5 text-sm text-ink-soft space-y-0.5">
                {c.manques.map((m) => <li key={m}>{m}</li>)}
              </ul>
            </div>
          )}

          <Question key={c.question ?? ''} resume={resume} onEcrit={onEcrit} />
        </>
      )}

      <footer className="mt-4 text-xs text-ink-faint">
        {resume.updated_at && c && `Écrit le ${dateCourte(resume.updated_at)} par ${resume.modele}${resume.duree_s != null ? ` en ${resume.duree_s} s` : ''}.`}
        {resume.erreur && <span className="text-danger"> Dernier essai échoué : {resume.erreur}</span>}
      </footer>
    </article>
  );
};

export const Resumes = () => {
  const [resumes, setResumes] = useState<ResumeProjet[] | null>(null);
  const minuterie = useRef<number>();

  const charger = useCallback(async () => {
    try {
      setResumes(await resumesApi.lister());
    } catch {
      setResumes((r) => r ?? []);
    }
  }, []);

  useEffect(() => {
    charger();
  }, [charger]);

  // Tant qu'un résumé s'écrit, on relit la liste toutes les 3 secondes
  useEffect(() => {
    window.clearTimeout(minuterie.current);
    if (resumes?.some((r) => r.en_cours)) minuterie.current = window.setTimeout(charger, 3000);
    return () => window.clearTimeout(minuterie.current);
  }, [resumes, charger]);

  const refaire = async (id: number) => {
    try {
      const r = await resumesApi.refaire(id);
      setResumes((liste) => liste?.map((x) => (x.project_id === id ? { ...r, en_cours: true } : x)) ?? null);
    } catch {
      // l'intercepteur affiche déjà l'erreur
    }
  };

  const ecrits = resumes?.filter((r) => r.contenu).length ?? 0;

  return (
    <div className="min-h-screen bg-paper">
      <Navbar />
      <div className="flex">
        <Sidebar />
        <main className="flex-1 min-w-0 p-6 lg:p-10 max-w-4xl">
          <header className="mb-8">
            <p className="kicker">L'assistant</p>
            <h1 className="font-display text-4xl text-ink mt-1">Résumés</h1>
            <div className="rule-strong mt-4" />
            <p className="mt-4 text-ink-soft">
              Ce que le modèle local retient de chacun de tes projets en cours, d'après l'outil, la fiche .md
              et les fichiers du dossier. Relis-les : c'est sur eux que l'assistant s'appuiera pour te proposer
              un projet. Un résumé se refait de lui-même quand le projet change.
            </p>
            {resumes && (
              <p className="mt-2 text-xs text-ink-faint">
                {ecrits} résumé{ecrits > 1 ? 's' : ''} sur {resumes.length} projet{resumes.length > 1 ? 's' : ''} en cours
              </p>
            )}
          </header>

          {resumes === null ? (
            <div className="py-12 flex justify-center"><Loader size="lg" label="Lecture des résumés…" /></div>
          ) : resumes.length === 0 ? (
            <p className="text-ink-faint">Aucun projet en cours.</p>
          ) : (
            <div className="space-y-6">
              {resumes.map((r) => (
                <Carte key={r.project_id} resume={r} onRefaire={() => refaire(r.project_id)} onEcrit={charger} />
              ))}
            </div>
          )}
        </main>
      </div>
    </div>
  );
};

export default Resumes;

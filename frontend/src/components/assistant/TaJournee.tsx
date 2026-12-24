/**
 * Ta journée, en conversation (retour de Tom, 10/12) : il raconte sa journée
 * comme il veut ; l'assistant répond, pose une question, propose UN geste ou
 * propose d'agir lui-même (« Vas-y »). Les boutons sous une proposition sont
 * des raccourcis ; le soir, « où en es-tu ? ».
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Bot, CalendarPlus, Clock, Loader2, Send, Sparkles, User } from 'lucide-react';
import toast from 'react-hot-toast';
import { assistantApi } from '../../services/assistantApi';
import { tasksService } from '../../services/tasks';
import { usePolling } from '../../hooks/usePolling';
import { MarkdownViewer } from '../tasks/taskTypeUtils';
import { Reperes } from './Reperes';
import {
  Aujourdhui, Bilan, CreneauAInscrire, DocumentPrepare, enHeures, MessageAssistant, PropositionAssistant, ReponseAssistant,
} from '../../types/assistant.types';

const champ = 'w-full px-3 py-2 border border-ink-line bg-paper text-sm focus:border-accent focus:outline-none';
const bouton = 'px-3 py-1.5 border border-ink-line text-sm text-ink hover:border-accent hover:text-accent disabled:opacity-50';
const boutonPlein = 'px-3 py-1.5 bg-ink text-paper text-sm hover:bg-accent disabled:opacity-50';

const TEMPS = [15, 30, 45, 60, 90, 120, 150, 180, 240, 300, 360, 480, 600, 720, 900, 1200, 1500, 1800];
const BILANS: { valeur: Bilan; libelle: string }[] = [
  { valeur: 'fait', libelle: 'Fait' }, { valeur: 'en_partie', libelle: 'En partie' }, { valeur: 'pas_fait', libelle: 'Pas fait' },
];

const Pastilles = ({ p }: { p: PropositionAssistant }) => (
  <p className="mt-1.5 flex flex-wrap items-center gap-2 text-xs">
    <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-ink-line"><Clock className="w-3 h-3" /> ~{enHeures(p.duree_corrigee_min)}</span>
    <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-ink-line">
      {p.qui === 'ia' ? <><Bot className="w-3 h-3" /> l'IA peut le faire</> : <><User className="w-3 h-3" /> pour toi</>}
    </span>
    {p.tache_id && <Link to={`/tasks/${p.tache_id}`} className="text-accent hover:underline">tâche #{p.tache_id}</Link>}
  </p>
);

const BilanDuSoir = ({ p, onFait }: { p: PropositionAssistant; onFait: (a: Aujourdhui) => void }) => {
  const [choix, setChoix] = useState<Bilan | null>(null);
  const [duree, setDuree] = useState(p.duree_corrigee_min);
  const envoyer = async (bilan: Bilan) => {
    try {
      onFait(await assistantApi.bilan(p.id, bilan, bilan === 'pas_fait' ? undefined : duree));
      toast.success('Noté, merci');
    } catch {
      // l'intercepteur affiche déjà l'erreur
    }
  };
  return (
    <section className="mb-8 border border-accent p-4">
      <p className="kicker mb-1">Où en es-tu ?</p>
      <p className="text-ink"><Link to={`/projects/${p.project_id}`} className="hover:text-accent">{p.projet}</Link> — {p.geste}</p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {BILANS.map((b) => (
          <button key={b.valeur} onClick={() => (b.valeur === 'pas_fait' ? envoyer(b.valeur) : setChoix(b.valeur))}
                  className={choix === b.valeur ? boutonPlein : bouton}>{b.libelle}</button>
        ))}
        {choix && (
          <>
            <span className="text-sm text-ink-soft ml-2">en</span>
            <select aria-label="Durée réelle" value={duree} onChange={(e) => setDuree(Number(e.target.value))}
                    className="px-2 py-1 border border-ink-line bg-paper text-sm">
              {[...new Set([...TEMPS.slice(0, 11), duree])].sort((a, b) => a - b).map((m) => <option key={m} value={m}>{enHeures(m)}</option>)}
            </select>
            <button onClick={() => envoyer(choix)} className={boutonPlein}>Noter</button>
          </>
        )}
      </div>
    </section>
  );
};

// L'API renvoie la valeur de l'enum (« ready ») : on compare sans la casse
const aGenerer = (statut: string) => ['ready', 'created'].includes(statut.toLowerCase());

const CestParti = ({ p }: { p: PropositionAssistant }) => {
  const [tache, setTache] = useState<number | null>(p.tache_preparee_id);
  const [attente, setAttente] = useState(false);
  const preparer = async () => {
    setAttente(true);
    try {
      const t = await assistantApi.preparer(p.id);
      if (aGenerer(t.statut)) await tasksService.generateTask(t.tache_id);
      setTache(t.tache_id);
      toast.success("L'IA s'y met");
    } catch {
      // l'intercepteur affiche déjà l'erreur (ex. un autre travail en cours)
    } finally {
      setAttente(false);
    }
  };
  const peutPreparer = p.ia_peut_preparer || p.qui === 'ia';
  return (
    <article className="mt-3 border border-accent p-4">
      <p className="kicker">C'est parti</p>
      <h3 className="font-display text-xl text-ink mt-1">
        <Link to={`/projects/${p.project_id}`} className="hover:text-accent">{p.projet}</Link>
      </h3>
      {p.geste && <p className="mt-2 text-ink">{p.geste}</p>}
      <Pastilles p={p} />
      {peutPreparer && (
        <div className="mt-4 border-t border-ink-line pt-3">
          {tache ? (
            <Link to={`/tasks/${tache}`} className="text-sm text-accent hover:underline">Voir ce que l'IA prépare</Link>
          ) : (
            <button onClick={preparer} disabled={attente} className={`${bouton} inline-flex items-center gap-1.5`}>
              {attente ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
              Demander à l'IA de préparer{p.ia_peut_preparer ? ` : ${p.ia_peut_preparer}` : ' ce geste'}
            </button>
          )}
        </div>
      )}
      <p className="mt-3 text-xs text-ink-faint">Ce soir, je te demanderai où tu en es.</p>
    </article>
  );
};

const REPONSES: { valeur: ReponseAssistant; libelle: string }[] = [
  { valeur: 'oui', libelle: 'Oui' },
  { valeur: 'autre_chose', libelle: 'Autre chose' },
  { valeur: 'pas_en_ce_moment', libelle: 'Pas en ce moment' },
  { valeur: 'pas_aujourdhui', libelle: "Pas aujourd'hui" },
];
const LIBELLES_REPONSE: Record<string, string> = {
  oui: 'acceptée', autre_chose: 'autre chose', pas_en_ce_moment: 'pas en ce moment',
  pas_aujourdhui: "pas aujourd'hui", sans_suite: 'laissée de côté',
};

type Repondre = (r: { reponse: ReponseAssistant | 'sans_suite'; proposition_id: number }) => Promise<void>;

const CarteProposition = ({ p, occupe, onRepondre }: { p: PropositionAssistant; occupe: boolean; onRepondre: Repondre }) => {
  if (p.reponse === 'oui') return <CestParti p={p} />;
  return (
    <div className="mt-3 border border-ink-line p-4">
      <p className="text-ink">
        <Link to={`/projects/${p.project_id}`} className="font-display text-lg hover:text-accent">{p.projet}</Link>
        {p.geste && <span className="text-ink-soft"> — {p.geste}</span>}
      </p>
      <Pastilles p={p} />
      {p.reponse ? (
        <p className="mt-2 text-xs text-ink-faint">Réponse : {LIBELLES_REPONSE[p.reponse] ?? p.reponse}</p>
      ) : (
        <div className="mt-3 flex flex-wrap gap-2">
          {REPONSES.map((r) => (
            <button key={r.valeur} disabled={occupe} onClick={() => onRepondre({ reponse: r.valeur, proposition_id: p.id })}
                    className={r.valeur === 'oui' ? boutonPlein : bouton}>{r.libelle}</button>
          ))}
        </div>
      )}
    </div>
  );
};

const enCours = (d: DocumentPrepare) => ['ready', 'generating'].includes(d.statut.toLowerCase());

/** Où en est chaque document, et ce qu'il attend de lui : il répond ici, sans ouvrir la tâche */
const DocumentsPrepares = ({ documents }: { documents: DocumentPrepare[] }) => (
  <ul className="mt-3 space-y-3">
    {documents.map((d) => (
      <li key={d.tache_id} className="text-sm">
        <span className="flex items-baseline gap-2">
          {d.statut.toLowerCase() === 'generating'
            ? <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin self-center" />
            : enCours(d) ? <Clock className="w-3.5 h-3.5 shrink-0 self-center text-ink-faint" /> : null}
          <Link to={`/tasks/${d.tache_id}`} className="text-accent hover:underline">{d.titre}</Link>
          <span className="text-xs text-ink-faint">
            {d.statut.toLowerCase() === 'generating' ? "en cours d'écriture"
              : d.statut.toLowerCase() === 'ready' ? 'ensuite'
              : d.statut.toLowerCase() === 'failed' ? "n'a pas abouti"
              : d.erreurs.length > 0 ? 'écrit, des totaux à vérifier'
              : d.points.length > 0 ? `écrit, ${d.points.length} point${d.points.length > 1 ? 's' : ''} à compléter` : 'prêt'}
          </span>
        </span>
        {!enCours(d) && d.erreurs.length + d.points.length > 0 && (
          <ul className="mt-1 ml-4 list-disc text-ink-soft space-y-0.5">
            {[...d.erreurs, ...d.points].map((p) => <li key={p}>{p}</li>)}
          </ul>
        )}
        {!enCours(d) && (d.retires?.length ?? 0) + (d.a_verifier?.length ?? 0) > 0 && (
          <p className="mt-1 text-xs text-ink-faint">
            {[d.retires?.length ? `${d.retires.length} explication${d.retires.length > 1 ? 's' : ''} non confirmée${d.retires.length > 1 ? 's' : ''} par tes fichiers, retirée${d.retires.length > 1 ? 's' : ''}` : '',
              d.a_verifier?.length ? `${d.a_verifier.length} à relire` : ''].filter(Boolean).join(' · ')} (détail dans le document)
          </p>
        )}
      </li>
    ))}
    {documents.some((d) => !enCours(d) && d.points.length > 0) && (
      <li className="text-xs text-ink-faint">Réponds ici : je reprendrai le document avec tes réponses.</li>
    )}
  </ul>
);

const CarteAction = ({ p, occupe, onRepondre, onLancee }: {
  p: PropositionAssistant; occupe: boolean; onRepondre: Repondre; onLancee: () => void;
}) => {
  const [attente, setAttente] = useState(false);
  const lancer = async () => {
    setAttente(true);
    try {
      const t = await assistantApi.lancer(p.id);
      if (aGenerer(t.statut)) await tasksService.generateTask(t.tache_id);
      toast.success("L'IA s'y met");
      onLancee();
    } catch {
      // l'intercepteur affiche déjà l'erreur (ex. un autre travail en cours)
    } finally {
      setAttente(false);
    }
  };
  return (
    <div className="mt-3 border border-accent p-4">
      <p className="kicker flex items-center gap-1.5"><Sparkles className="w-3.5 h-3.5" />
        {!p.tache_preparee_id ? "Je peux m'en occuper" : p.documents?.some(enCours) ? "Je m'en occupe" : "C'est écrit"}
      </p>
      {!p.tache_preparee_id && (p.a_ecrire?.length ?? 0) > 0 ? (
        <ul className="mt-1 ml-4 list-disc text-ink">{p.a_ecrire!.map((t) => <li key={t}>{t}</li>)}</ul>
      ) : !p.documents?.length && <p className="mt-1 text-ink">{p.geste}</p>}
      <p className="mt-1 text-xs text-ink-faint">
        Pour toi : ~{enHeures(p.duree_corrigee_min)} de relecture
        {p.projet && <> · <Link to={`/projects/${p.project_id}`} className="hover:text-accent">{p.projet}</Link></>}
      </p>
      {p.tache_preparee_id ? (
        <div className="mt-3">
          <DocumentsPrepares documents={p.documents ?? []} />
          {p.ou_trouver && (
            <p className="mt-1 text-xs text-ink-soft break-all">
              Où le retrouver : <code>{p.ou_trouver}</code>
            </p>
          )}
        </div>
      ) : p.reponse ? (
        <p className="mt-2 text-xs text-ink-faint">Réponse : {LIBELLES_REPONSE[p.reponse] ?? p.reponse}</p>
      ) : (
        <div className="mt-3 flex flex-wrap gap-2">
          <button onClick={lancer} disabled={attente || occupe} className={`${boutonPlein} inline-flex items-center gap-1.5`}>
            {attente ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />} Vas-y
          </button>
          <button disabled={occupe} onClick={() => onRepondre({ reponse: 'sans_suite', proposition_id: p.id })} className={bouton}>Non merci</button>
        </div>
      )}
    </div>
  );
};

/** Reprendre un travail déjà préparé, dans la même tâche (11/12 : l'assistant en créait une autre) */
const CarteReprise = ({ r, onLancee }: { r: NonNullable<MessageAssistant['refaire']>; onLancee: () => void }) => {
  const [attente, setAttente] = useState(false);
  const reparti = ['ready', 'generating'].includes(r.statut.toLowerCase());
  const refaire = async () => {
    setAttente(true);
    try {
      await tasksService.refaire(r.tache_id);
      await tasksService.generateTask(r.tache_id);
      toast.success("C'est reparti, avec tes réponses");
      onLancee();
    } catch {
      // l'intercepteur affiche l'erreur
    } finally {
      setAttente(false);
    }
  };
  return (
    <div className="mt-3 border border-accent p-4">
      <p className="kicker flex items-center gap-1.5"><Sparkles className="w-3.5 h-3.5" /> Reprendre</p>
      <p className="mt-1 text-ink">{r.titre}</p>
      <p className="mt-1 text-xs text-ink-faint">Avec ce que tu as écrit sous la tâche et ici</p>
      {reparti ? (
        <Link to={`/tasks/${r.tache_id}`} className="mt-3 inline-block text-sm text-accent hover:underline">Voir où ça en est</Link>
      ) : (
        <div className="mt-3 flex flex-wrap gap-2">
          <button onClick={refaire} disabled={attente} className={`${boutonPlein} inline-flex items-center gap-1.5`}>
            {attente ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />} Refaire
          </button>
          <Link to={`/tasks/${r.tache_id}`} className={bouton}>Relire d'abord</Link>
        </div>
      )}
    </div>
  );
};

const MISE_EN_FORME = /\*\*|`|^\s*(\d+\.|-) /m;

const Bulle = ({ m, children }: { m: Pick<MessageAssistant, 'role' | 'texte'>; children?: React.ReactNode }) => (
  <div className={`flex ${m.role === 'tom' ? 'justify-end' : 'justify-start'}`}>
    <div className={`max-w-[85%] ${m.role === 'tom' ? 'bg-ink/5 px-4 py-2.5' : ''}`}>
      {m.role !== 'tom' && MISE_EN_FORME.test(m.texte) ? (
        // Une réponse d'après le dossier d'un projet : étapes numérotées, chemins (13/12)
        <MarkdownViewer content={m.texte} />
      ) : (
        <p className="text-ink whitespace-pre-line">{m.texte}</p>
      )}
      {children}
    </div>
  </div>
);

const DEMAIN_OU_DATE = (c: CreneauAInscrire) =>
  c.jour === 'demain' ? 'demain ' : c.jour === 'autre' && c.date ? `le ${c.date.slice(8, 10)}/${c.date.slice(5, 7)} ` : '';

const AInscrire = ({ creneaux, onChange }: { creneaux: CreneauAInscrire[]; onChange: (a: Aujourdhui) => void }) => {
  const [attente, setAttente] = useState(false);
  const agir = async (appel: () => Promise<Aujourdhui>) => {
    setAttente(true);
    try {
      onChange(await appel());
    } catch {
      // l'intercepteur affiche l'erreur (pont avec Calendrier éteint, par exemple)
    } finally {
      setAttente(false);
    }
  };
  return (
    <div className="border border-ink-line p-4 max-w-[85%]">
      <p className="kicker flex items-center gap-1.5"><CalendarPlus className="w-3.5 h-3.5" /> Je l'inscris dans ton calendrier ?</p>
      <ul className="mt-2 text-ink space-y-0.5">
        {creneaux.map((c) => (
          <li key={`${c.jour}-${c.date}-${c.debut}-${c.quoi}`}>
            {DEMAIN_OU_DATE(c)}{c.debut.replace(':', ' h ')}–{c.fin.replace(':', ' h ')} · {c.quoi}
          </li>
        ))}
      </ul>
      <p className="mt-1 text-xs text-ink-faint">Dans un calendrier à part, « Atelier », que tu peux masquer.</p>
      <div className="mt-3 flex gap-2">
        <button disabled={attente} onClick={() => agir(assistantApi.inscrire)} className={`${boutonPlein} inline-flex items-center gap-1.5`}>
          {attente && <Loader2 className="w-4 h-4 animate-spin" />} Inscrire
        </button>
        <button disabled={attente} onClick={() => agir(assistantApi.ignorerCalendrier)} className={bouton}>Non</button>
      </div>
    </div>
  );
};

const ETATS_CALENDRIER: Record<string, string> = {
  injoignable: "Calendrier : le pont avec l'app Calendrier ne répond pas. Relance atelier.command.",
  a_demander: "Calendrier : l'accès n'a pas encore été accordé. Relance atelier.command et accepte la demande de macOS.",
  refuse: "Calendrier : l'accès a été refusé. Réglages Système → Confidentialité et sécurité → Calendriers.",
};

const TempsLibre = ({ etat, onChange }: { etat: Aujourdhui; onChange: (a: Aujourdhui) => void }) => {
  const j = etat.journee;
  if (!j || !j.lue_par_le_modele) return null;   // pas d'estimation du modèle : rien d'inventé à afficher
  const valeurs = [...new Set([...TEMPS, j.temps_libre_min, 0])].sort((a, b) => a - b);
  const corriger = async (temps_libre_min: number) => {
    try {
      onChange(await assistantApi.corriger({ temps_libre_min }));
    } catch {
      // idem
    }
  };
  return (
    <p className="mb-4 text-sm text-ink-soft flex flex-wrap items-center gap-2">
      {j.pris.length > 0 && <span>Pris : {j.pris.join(' · ')}.</span>}
      <span>Temps libre estimé</span>
      <select aria-label="Temps libre" value={j.temps_libre_min} onChange={(e) => corriger(Number(e.target.value))}
              className="px-2 py-0.5 border border-ink-line bg-paper text-sm focus:border-accent focus:outline-none">
        {valeurs.map((m) => <option key={m} value={m}>{m === 0 ? 'presque rien' : enHeures(m)}</option>)}
      </select>
    </p>
  );
};

/** compact : dans la petite fenêtre de la barre des menus (page /conversation), où seul
    le dernier échange reste affiché ; la conversation entière est dans l'atelier */
export const TaJournee = ({ compact = false }: { compact?: boolean }) => {
  const [etat, setEtat] = useState<Aujourdhui | null>(null);
  const [texte, setTexte] = useState('');
  const [attente, setAttente] = useState(false);
  // Revenir à un de mes messages pour le modifier et le renvoyer (14/12)
  const [enEdition, setEnEdition] = useState<{ index: number; texte: string } | null>(null);
  const bas = useRef<HTMLDivElement>(null);

  const charger = useCallback(async () => {
    try {
      setEtat(await assistantApi.aujourdhui());
    } catch {
      // idem
    }
  }, []);

  useEffect(() => { charger(); }, [charger]);
  // Un document s'écrit : la conversation le montre avancer, sans recharger la page
  const auTravail = !!etat?.fil.some((m) => m.action?.documents?.some(enCours)
    || ['ready', 'generating'].includes(m.refaire?.statut.toLowerCase() ?? ''));
  usePolling(charger, 6000, { enabled: auTravail && !attente, immediate: false });
  // Le café s'ouvre sur « où l'outil travaille » : on ne descend qu'après un nouveau message
  const vus = useRef<number | null>(null);
  const messages = etat?.fil.length;
  useEffect(() => {
    if (messages === undefined) return;
    if (!compact || attente || (vus.current !== null && vus.current !== messages)) bas.current?.scrollIntoView({ block: 'nearest' });
    vus.current = messages;
  }, [messages, attente, compact]);

  const parler = async (corps: { texte?: string; reponse?: ReponseAssistant | 'sans_suite'; proposition_id?: number }) => {
    setAttente(true);
    try {
      setEtat(await assistantApi.parler(corps));
      if (corps.texte) setTexte('');
    } catch {
      // l'intercepteur affiche l'erreur ; le texte reste dans le champ
    } finally {
      setAttente(false);
    }
  };

  // Efface le message `index` et tout ce qui suit ; renvoie faux si le serveur a refusé
  const revenir = async (index: number): Promise<boolean> => {
    if (!etat) return false;
    try {
      setEtat(await assistantApi.revenir(index, etat.fil[index].at));
      return true;
    } catch {
      charger(); // le fil a sans doute bougé : on le relit (l'intercepteur affiche l'erreur)
      return false;
    }
  };

  const renvoyer = async () => {
    if (!enEdition?.texte.trim() || attente) return;
    const { index, texte: nouveau } = enEdition;
    setAttente(true);
    const ok = await revenir(index);
    setAttente(false);
    if (ok) {
      setEnEdition(null);
      parler({ texte: nouveau.trim() });
    }
  };

  const effacer = async (index: number) => {
    if (!etat) return;
    const suivants = etat.fil.length - index - 1;
    const question = suivants > 0
      ? `Effacer ce message et ${suivants > 1 ? `les ${suivants} qui suivent` : 'celui qui suit'} ? La conversation reprendra à cet endroit (les propositions qui en sont nées disparaissent).`
      : 'Effacer ce message ?';
    if (!window.confirm(question)) return;
    const ancien = etat.fil[index].texte;
    if (await revenir(index)) setTexte(ancien); // à retravailler avant de le renvoyer
  };

  if (!etat) return null;
  // Au café, seulement le dernier échange : son dernier message et ce qui le suit
  const debut = compact ? Math.max(0, etat.fil.map((m) => m.role).lastIndexOf('tom')) : 0;
  const envoyer = () => texte.trim() && !attente && parler({ texte: texte.trim() });
  return (
    <section className={compact ? '' : 'mt-12'}>
      {!compact && <p className="kicker mb-3">Ta journée</p>}
      {!etat.modele_disponible && (
        <p className="mb-4 border border-warning px-3 py-2 text-sm text-warning">
          Le modèle local ne répond pas : Ollama est sans doute éteint. Lance <code>atelier.command</code> (ou l'app Ollama) puis recharge la page.
        </p>
      )}
      {etat.bilan_a_faire && <BilanDuSoir p={etat.bilan_a_faire} onFait={setEtat} />}
      {ETATS_CALENDRIER[etat.calendrier.etat] && (
        <p className="mb-3 text-xs text-ink-faint">{ETATS_CALENDRIER[etat.calendrier.etat]}</p>
      )}
      {!compact && <TempsLibre etat={etat} onChange={setEtat} />}
      {compact && debut > 1 && (
        <Link to="/assistant" className="mb-3 inline-block text-xs text-ink-faint hover:text-accent">
          Toute la conversation du jour →
        </Link>
      )}

      <div className="space-y-4">
        {!compact && etat.fil.length === 0 && <Bulle m={{ role: 'assistant', texte: etat.ouverture }} />}
        {etat.fil.map((m, i) =>
          i < debut ? null : enEdition?.index === i ? (
            <div key={`${i}-${m.at ?? ''}`} className="flex justify-end">
              <div className="w-full max-w-[85%]">
                <textarea
                  autoFocus
                  value={enEdition.texte}
                  onChange={(e) => setEnEdition({ index: i, texte: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); renvoyer(); }
                    if (e.key === 'Escape') setEnEdition(null);
                  }}
                  rows={Math.min(10, Math.max(2, enEdition.texte.split('\n').length + 1))}
                  className={champ}
                />
                <div className="mt-1 flex items-center justify-end gap-3 text-xs">
                  {i < etat.fil.length - 1 && (
                    <span className="mr-auto text-ink-faint">La suite de la conversation sera effacée.</span>
                  )}
                  <button onClick={() => setEnEdition(null)} className="text-ink-soft hover:text-ink">Annuler</button>
                  <button onClick={renvoyer} disabled={attente || !enEdition.texte.trim()} className={boutonPlein}>
                    Renvoyer
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <div key={`${i}-${m.at ?? ''}`}>
              <Bulle m={m}>
                {m.proposition && <CarteProposition p={m.proposition} occupe={attente} onRepondre={parler} />}
                {m.action && <CarteAction p={m.action} occupe={attente} onRepondre={parler} onLancee={charger} />}
                {m.refaire && <CarteReprise r={m.refaire} onLancee={charger} />}
                {(m.liens?.length ?? 0) > 0 && <Reperes liens={m.liens!} />}
              </Bulle>
              {m.role === 'tom' && !attente && (
                <div className="mt-1 flex justify-end gap-3 text-xs text-ink-faint">
                  <button onClick={() => setEnEdition({ index: i, texte: m.texte })} className="hover:text-ink">
                    Modifier
                  </button>
                  <button onClick={() => effacer(i)} className="hover:text-accent">Effacer</button>
                </div>
              )}
            </div>
          ),
        )}
        {!attente && etat.calendrier.a_inscrire.length > 0 && (
          <AInscrire creneaux={etat.calendrier.a_inscrire} onChange={setEtat} />
        )}
        {attente && (
          <p className="text-ink-faint inline-flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" /> Je réfléchis…</p>
        )}
        <div ref={bas} className={compact ? 'scroll-mb-28' : ''} />
      </div>

      <div data-occupe={attente || !!texte.trim() || enEdition !== null}
           className={`mt-5 flex gap-2 items-end ${compact ? 'sticky bottom-0 -mx-5 px-5 py-3 bg-paper border-t border-ink-line' : ''}`}>
        <textarea
          value={texte}
          onChange={(e) => setTexte(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); envoyer(); } }}
          rows={2}
          disabled={!etat.modele_disponible}
          placeholder={compact ? 'Où est ce projet ? Sur quoi tu travailles ? Ou raconte ta journée…' : etat.fil.length === 0 ? "Cours de 11 h à 18 h, train à 18 h 27, une réunion à préparer…" : 'Ta réponse (Entrée pour envoyer, Maj+Entrée pour aller à la ligne)'}
          className={champ}
        />
        <button onClick={envoyer} disabled={attente || !texte.trim() || !etat.modele_disponible}
                className={`${boutonPlein} shrink-0 inline-flex items-center gap-1.5`}>
          <Send className="w-4 h-4" /> Envoyer
        </button>
      </div>
    </section>
  );
};

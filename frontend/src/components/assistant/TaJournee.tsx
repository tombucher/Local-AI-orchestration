/**
 * Ta journée : ce que tu as à faire (texte libre) → le temps qui reste →
 * l'horizon → l'envie → UN projet proposé. Les réponses se donnent par
 * boutons ou avec tes mots ; le soir, « où en es-tu ? ».
 */

import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Bot, Clock, Loader2, Sparkles, User } from 'lucide-react';
import toast from 'react-hot-toast';
import { assistantApi } from '../../services/assistantApi';
import { tasksService } from '../../services/tasks';
import {
  Aujourdhui, Bilan, enHeures, Horizon, HORIZONS, PropositionAssistant, ReponseAssistant,
} from '../../types/assistant.types';

const champ = 'w-full px-3 py-2 border border-ink-line bg-paper text-sm focus:border-accent focus:outline-none';
const bouton = 'px-3 py-1.5 border border-ink-line text-sm text-ink hover:border-accent hover:text-accent disabled:opacity-50';
const boutonPlein = 'px-3 py-1.5 bg-ink text-paper text-sm hover:bg-accent disabled:opacity-50';

const TEMPS = [15, 30, 45, 60, 90, 120, 150, 180, 240, 300, 360, 480, 600, 720, 900, 1200, 1500, 1800];
const ENVIES = ['Fabriquer', 'Écrire', "Avancer l'administratif", 'Lire et chercher', 'Quelque chose de léger'];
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

const Journee = ({ etat, onChange }: { etat: Aujourdhui; onChange: (a: Aujourdhui) => void }) => {
  const j = etat.journee;
  const [edition, setEdition] = useState(!j);
  const [texte, setTexte] = useState(j?.texte ?? '');
  const [horizon, setHorizon] = useState<Horizon>(j?.horizon ?? 'jour');
  const [attente, setAttente] = useState(false);

  const lire = async () => {
    setAttente(true);
    try {
      onChange(await assistantApi.journee(texte, horizon));
      setEdition(false);
    } catch {
      // idem
    } finally {
      setAttente(false);
    }
  };

  const corriger = async (temps_libre_min: number) => {
    try {
      onChange(await assistantApi.corriger({ temps_libre_min }));
    } catch {
      // idem
    }
  };

  if (edition || !j) {
    return (
      <div>
        <label htmlFor="journee" className="text-ink block mb-2">Qu'as-tu à faire {horizon === 'jour' ? "aujourd'hui" : horizon === 'deux_jours' ? 'ces deux jours' : 'cette semaine'} ?</label>
        <textarea id="journee" value={texte} onChange={(e) => setTexte(e.target.value)} rows={3} className={champ}
                  placeholder="Rendez-vous, obligations, ce qui est déjà prévu… en vrac. Rien ? Laisse vide." />
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {HORIZONS.map((h) => (
            <button key={h.valeur} onClick={() => setHorizon(h.valeur)} className={horizon === h.valeur ? boutonPlein : bouton}>{h.libelle}</button>
          ))}
          <span className="flex-1" />
          {j && <button onClick={() => setEdition(false)} className="text-sm text-ink-soft hover:text-ink">Annuler</button>}
          <button onClick={lire} disabled={attente} className={boutonPlein}>
            {attente ? <span className="inline-flex items-center gap-1.5"><Loader2 className="w-4 h-4 animate-spin" /> Je lis ta journée…</span> : 'Continuer'}
          </button>
        </div>
      </div>
    );
  }

  const valeurs = [...new Set([...TEMPS, j.temps_libre_min])].sort((a, b) => a - b);
  return (
    <div className="text-ink">
      {!j.lue_par_le_modele && (
        <p className="text-sm text-warning mb-1">
          Je n'ai pas pu lire ta journée (le modèle ne répondait pas) : ce temps est une estimation par défaut, corrige-le ou clique sur « modifier » pour la relire.
        </p>
      )}
      {j.pris.length > 0 && <p className="text-sm text-ink-soft">Pris : {j.pris.join(' · ')}</p>}
      {j.organisation && <p className="text-sm text-ink-soft">{j.organisation}</p>}
      <p className="mt-1 flex flex-wrap items-center gap-2">
        Il te reste environ
        <select aria-label="Temps libre" value={j.temps_libre_min} onChange={(e) => corriger(Number(e.target.value))}
                className="px-2 py-1 border border-ink-line bg-paper text-sm focus:border-accent focus:outline-none">
          {valeurs.map((m) => <option key={m} value={m}>{enHeures(m)}</option>)}
        </select>
        {j.horizon !== 'jour' && <span className="text-ink-soft">sur {j.horizon === 'deux_jours' ? 'deux jours' : 'la semaine'}</span>}
        <button onClick={() => setEdition(true)} className="text-xs text-ink-soft hover:text-accent ml-2">modifier</button>
      </p>
    </div>
  );
};

const Envie = ({ onPropose }: { onPropose: (envie: string) => Promise<void> }) => {
  const [envie, setEnvie] = useState('');
  const [attente, setAttente] = useState(false);
  const lancer = async () => {
    setAttente(true);
    await onPropose(envie);
    setAttente(false);
  };
  return (
    <div className="mt-6">
      <label htmlFor="envie" className="text-ink block mb-2">Et tu as envie de quoi ?</label>
      <div className="flex flex-wrap gap-2 mb-2">
        {ENVIES.map((e) => (
          <button key={e} onClick={() => setEnvie(envie === e ? '' : e)} className={envie === e ? boutonPlein : bouton}>{e}</button>
        ))}
      </div>
      <div className="flex gap-2">
        <input id="envie" value={envie} onChange={(e) => setEnvie(e.target.value)} className={champ}
               onKeyDown={(e) => e.key === 'Enter' && !attente && lancer()}
               placeholder="Ou avec tes mots (facultatif)" />
        <button onClick={lancer} disabled={attente} className={`${boutonPlein} shrink-0`}>
          {attente ? <span className="inline-flex items-center gap-1.5"><Loader2 className="w-4 h-4 animate-spin" /> Je regarde tes projets…</span> : 'Propose-moi un projet'}
        </button>
      </div>
    </div>
  );
};

const REPONSES: { valeur: ReponseAssistant; libelle: string }[] = [
  { valeur: 'oui', libelle: 'Oui' },
  { valeur: 'autre_chose', libelle: 'Autre chose' },
  { valeur: 'pas_en_ce_moment', libelle: 'Pas en ce moment' },
  { valeur: 'pas_aujourdhui', libelle: "Pas aujourd'hui" },
];

const Proposition = ({ p, onReponse }: { p: PropositionAssistant; onReponse: (r: { reponse?: ReponseAssistant; texte?: string }) => Promise<void> }) => {
  const [texte, setTexte] = useState('');
  const [attente, setAttente] = useState(false);
  const envoyer = async (r: { reponse?: ReponseAssistant; texte?: string }) => {
    setAttente(true);
    await onReponse(r);
    setAttente(false);
    setTexte('');
  };
  return (
    <article className="mt-6 border border-ink-line p-5">
      <p className="kicker">{p.espace ?? 'Je te propose'}</p>
      <h3 className="font-display text-2xl text-ink mt-1">
        <Link to={`/projects/${p.project_id}`} className="hover:text-accent">{p.projet}</Link>
      </h3>
      {p.raison && <p className="mt-2 text-ink">{p.raison}</p>}
      {p.source === 'regle' && <p className="mt-1 text-xs text-ink-faint">Choisi sans le modèle, par une règle simple (échéance, puis projet oublié).</p>}
      {p.geste && <p className="mt-3 text-ink-soft"><span className="text-ink-faint">Le geste : </span>{p.geste}</p>}
      <Pastilles p={p} />
      <div className="mt-4 flex flex-wrap gap-2">
        {REPONSES.map((r) => (
          <button key={r.valeur} disabled={attente} onClick={() => envoyer({ reponse: r.valeur })}
                  className={r.valeur === 'oui' ? boutonPlein : bouton}>{r.libelle}</button>
        ))}
      </div>
      <div className="mt-3 flex gap-2">
        <input value={texte} onChange={(e) => setTexte(e.target.value)} className={champ}
               onKeyDown={(e) => e.key === 'Enter' && texte.trim() && !attente && envoyer({ texte })}
               placeholder="Ou réponds avec tes mots : « oui mais cet après-midi », « pas de code aujourd'hui »…" />
        <button disabled={attente || !texte.trim()} onClick={() => envoyer({ texte })} className={`${bouton} shrink-0`}>
          {attente ? <Loader2 className="w-4 h-4 animate-spin" /> : 'Envoyer'}
        </button>
      </div>
    </article>
  );
};

const CestParti = ({ p }: { p: PropositionAssistant }) => {
  const [tache, setTache] = useState<number | null>(p.tache_preparee_id);
  const [attente, setAttente] = useState(false);
  const preparer = async () => {
    setAttente(true);
    try {
      const t = await assistantApi.preparer(p.id);
      if (t.statut === 'READY' || t.statut === 'CREATED') await tasksService.generateTask(t.tache_id);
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
    <article className="mt-6 border border-accent p-5">
      <p className="kicker">C'est parti</p>
      <h3 className="font-display text-2xl text-ink mt-1">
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

export const TaJournee = () => {
  const [etat, setEtat] = useState<Aujourdhui | null>(null);
  const [fin, setFin] = useState<string | null>(null);

  const charger = useCallback(async () => {
    try {
      const a = await assistantApi.aujourdhui();
      setEtat(a);
      setFin(a.fin);
    } catch {
      // idem
    }
  }, []);

  useEffect(() => { charger(); }, [charger]);

  const appliquer = (a: Aujourdhui) => { setEtat(a); setFin(a.fin); };

  const proposer = async (envie: string) => {
    try {
      appliquer(await assistantApi.proposer(envie));
    } catch {
      // idem
    }
  };

  const repondre = async (r: { reponse?: ReponseAssistant; texte?: string }) => {
    if (!etat?.proposition) return;
    try {
      const sortie = await assistantApi.repondre(etat.proposition.id, r);
      if (sortie.contrainte) toast(`Retenu : ${sortie.contrainte}`);
      if (sortie.reponse === 'oui') {
        await charger();
      } else {
        setEtat({ ...etat, proposition: sortie.proposition });
        setFin(sortie.fin);
      }
    } catch {
      // idem
    }
  };

  if (!etat) return null;
  const j = etat.journee;
  return (
    <section className="mt-12">
      <p className="kicker mb-3">Ta journée</p>
      {!etat.modele_disponible && (
        <p className="mb-4 border border-warning px-3 py-2 text-sm text-warning">
          Le modèle local ne répond pas : Ollama est sans doute éteint. Lance <code>atelier.command</code> (ou l'app Ollama) puis recharge la page.
          Sans lui, je ne peux ni lire ta journée ni choisir avec toi.
        </p>
      )}
      {etat.bilan_a_faire && <BilanDuSoir p={etat.bilan_a_faire} onFait={appliquer} />}
      <Journee key={`journee-${j?.id ?? 0}`} etat={etat} onChange={appliquer} />
      {j && etat.acceptee && <CestParti p={etat.acceptee} />}
      {j && !etat.acceptee && etat.proposition && <Proposition key={`proposition-${etat.proposition.id}`} p={etat.proposition} onReponse={repondre} />}
      {j && fin && <p className="mt-6 text-ink-soft">{fin}</p>}
      {j && !etat.acceptee && !etat.proposition && !fin && <Envie onPropose={proposer} />}
    </section>
  );
};

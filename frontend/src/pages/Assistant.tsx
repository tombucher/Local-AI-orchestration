/**
 * L'assistant du matin (lot 2). D'abord le café : 5 à 10 minutes à
 * l'ouverture, les trouvailles des veilles du jour et 1 à 3 idées pour la
 * journée. Chaque veille du café a SON jour : pas toutes les veilles tous
 * les jours.
 */

import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Coffee, ExternalLink, Lightbulb, Loader2, Plus } from 'lucide-react';
import toast from 'react-hot-toast';
import { Navbar } from '../components/Layout/Navbar';
import { Sidebar } from '../components/Layout/Sidebar';
import Loader from '../components/ui/Loader';
import { cafeApi } from '../services/cafeApi';
import { tasksService } from '../services/tasks';
import { TaJournee } from '../components/assistant/TaJournee';
import { Cafe, IdeeDuJour, JOURS, Portee, PORTEES, VeilleCafe } from '../types/cafe.types';

/** Raisons courantes de « Pas utile » : un clic, ou ses propres mots */
const RAISONS = ['Hors sujet', 'Pas une vraie ressource', 'Déjà connu', 'Trop loin de chez moi', 'Périmé'];

const court = (texte: string | null, max = 180) =>
  !texte ? '' : texte.length <= max ? texte : `${texte.slice(0, max).trimEnd()}…`;

/** « dimanche soir » : le passage a lieu la veille au soir du jour de service */
const passage = (iso: string | null) => {
  if (!iso) return '';
  const d = new Date(iso);
  const jour = d.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric' });
  const aujourdhui = new Date().toDateString() === d.toDateString();
  return d.getTime() <= Date.now() ? 'passe dès que la machine est libre'
    : `passe ${aujourdhui ? 'ce soir' : `${jour} au soir`}`;
};

const ChoixJour = ({ jour, onChange, label }: { jour: number; onChange: (j: number) => void; label: string }) => (
  <select
    aria-label={label}
    value={jour}
    onChange={(e) => onChange(Number(e.target.value))}
    className="px-2 py-1 border border-ink-line bg-paper text-sm focus:border-accent focus:outline-none"
  >
    {JOURS.map((j, i) => <option key={j} value={i}>le {j}</option>)}
  </select>
);

type ChampsVeille = { nom: string; portee: Portee; mots_cles: string; jour: number; description: string };

const champVeille = 'w-full px-3 py-2 border border-ink-line bg-paper text-sm focus:border-accent focus:outline-none';

/** Le même formulaire pour créer une veille du café et pour la modifier */
const FormulaireVeille = ({ initial, libelle, enCours, onValider, onAnnuler }: {
  initial: ChampsVeille; libelle: string; enCours: string;
  onValider: (v: ChampsVeille) => Promise<boolean>; onAnnuler: () => void;
}) => {
  const [v, setV] = useState<ChampsVeille>(initial);
  const [attente, setAttente] = useState(false);
  const maj = (c: Partial<ChampsVeille>) => setV((x) => ({ ...x, ...c }));

  const valider = async (e: FormEvent) => {
    e.preventDefault();
    setAttente(true);
    const ok = await onValider(v);
    setAttente(false);
    if (ok) onAnnuler();
  };

  return (
    <form onSubmit={valider} className="mt-2 mb-2 border border-ink-line p-4 space-y-3">
      <input aria-label="Nom de la veille" value={v.nom} onChange={(e) => maj({ nom: e.target.value })} required
             placeholder="Nom (ex. Résidences d'artistes)" className={champVeille} />
      <textarea aria-label="Mots-clés" value={v.mots_cles} onChange={(e) => maj({ mots_cles: e.target.value })} required rows={2}
                placeholder="Mots-clés, séparés par des virgules" className={champVeille} />
      <textarea aria-label="Description" value={v.description} onChange={(e) => maj({ description: e.target.value })} rows={2}
                maxLength={500} placeholder="Ce que tu cherches, en une ou deux phrases (facultatif : aide à trier ce qui est pertinent)"
                className={champVeille} />
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <select aria-label="Portée de la veille" value={v.portee} onChange={(e) => maj({ portee: e.target.value as Portee })}
                className="px-2 py-1 border border-ink-line bg-paper text-sm focus:border-accent focus:outline-none">
          {PORTEES.map((p) => <option key={p.valeur} value={p.valeur}>{p.libelle}</option>)}
        </select>
        <span className="text-ink-soft">servie</span>
        <ChoixJour jour={v.jour} onChange={(jour) => maj({ jour })} label="Jour de la veille" />
        <span className="flex-1" />
        <button type="button" onClick={onAnnuler} className="text-ink-soft hover:text-ink">Annuler</button>
        <button type="submit" disabled={attente} className="px-3 py-1.5 bg-ink text-paper hover:bg-accent disabled:opacity-50">
          {attente ? enCours : libelle}
        </button>
      </div>
    </form>
  );
};

const NouvelleVeille = ({ onCreee }: { onCreee: () => void }) => {
  const [ouvert, setOuvert] = useState(false);

  const creer = async (v: ChampsVeille) => {
    try {
      await cafeApi.creer({ ...v, description: v.description.trim() || undefined });
      toast.success('Veille créée : un premier passage est lancé');
      onCreee();
      return true;
    } catch {
      return false; // l'intercepteur affiche déjà l'erreur
    }
  };

  if (!ouvert) {
    return (
      <button onClick={() => setOuvert(true)} className="mt-4 inline-flex items-center gap-1.5 text-sm text-accent hover:underline">
        <Plus className="w-4 h-4" /> Nouvelle veille du café
      </button>
    );
  }
  return (
    <FormulaireVeille initial={{ nom: '', portee: 'actualites', mots_cles: '', jour: 3, description: '' }}
                      libelle="Créer" enCours="Création…" onValider={creer} onAnnuler={() => setOuvert(false)} />
  );
};

const LigneVeille = ({ veille, onChange }: { veille: VeilleCafe; onChange: () => void }) => {
  const [edition, setEdition] = useState(false);
  const changer = async (c: Parameters<typeof cafeApi.changer>[1]) => {
    try {
      await cafeApi.changer(veille.id, c);
      onChange();
      return true;
    } catch {
      return false; // idem
    }
  };
  if (edition) {
    return (
      <li>
        <FormulaireVeille
          initial={{ nom: veille.nom, portee: veille.portee as Portee, mots_cles: veille.mots_cles.join(', '),
                     jour: veille.jour ?? 0, description: veille.description ?? '' }}
          libelle="Enregistrer" enCours="Enregistrement…"
          onValider={(v) => changer(v)} onAnnuler={() => setEdition(false)}
        />
      </li>
    );
  }
  return (
    <li className={`flex flex-wrap items-center gap-3 py-2 ${veille.actif ? '' : 'opacity-60'}`}>
      <span className="text-ink min-w-0 flex-1">{veille.nom}</span>
      {veille.actif && <span className="text-xs text-ink-faint">{veille.en_preparation ? 'en préparation…' : passage(veille.prochain_passage)}</span>}
      <ChoixJour jour={veille.jour ?? 0} onChange={(jour) => changer({ jour })} label={`Jour de ${veille.nom}`} />
      <button onClick={() => setEdition(true)} className="text-xs text-ink-soft hover:text-accent">Modifier</button>
      <button onClick={() => changer({ actif: !veille.actif })} className="text-xs text-ink-soft hover:text-accent w-16 text-right">
        {veille.actif ? 'Arrêter' : 'Reprendre'}
      </button>
    </li>
  );
};

export const Assistant = () => {
  const [cafe, setCafe] = useState<Cafe | null>(null);
  const [idees, setIdees] = useState<IdeeDuJour[] | null>(null);
  const minuterie = useRef<number>();

  const charger = useCallback(async () => {
    try {
      const c = await cafeApi.lire();
      setCafe(c);
      return c;
    } catch {
      return null;
    }
  }, []);

  const chargerIdees = useCallback(async () => {
    setIdees(null);
    try {
      setIdees(await cafeApi.idees());
    } catch {
      setIdees([]);
    }
  }, []);

  useEffect(() => {
    charger().then((c) => c && (c.trouvailles.length > 0 || c.pour_tes_projets.length > 0) ? chargerIdees() : setIdees([]));
  }, [charger, chargerIdees]);

  // Une veille du jour se prépare : on relit toutes les 15 secondes
  useEffect(() => {
    window.clearTimeout(minuterie.current);
    if (cafe?.veilles_du_jour.some((v) => v.en_preparation)) {
      minuterie.current = window.setTimeout(async () => {
        const c = await charger();
        if (c && !c.veilles_du_jour.some((v) => v.en_preparation) && c.trouvailles.length > 0) chargerIdees();
      }, 15000);
    }
    return () => window.clearTimeout(minuterie.current);
  }, [cafe, charger, chargerIdees]);

  // Une trouvaille pour un projet : on la garde (le projet la retient, la veille
  // apprend ce registre) ou on l'écarte (la veille apprend à ne plus la servir)
  const retirer = (id: number) =>
    setCafe((c) => c && { ...c, pour_tes_projets: c.pour_tes_projets.filter((t) => t.id !== id) });
  const [pourquoi, setPourquoi] = useState<{ id: number; raison: string } | null>(null);
  const [enCours, setEnCours] = useState<number | null>(null);
  const [versionJournee, setVersionJournee] = useState(0);

  const garder = async (id: number) => {
    try {
      await tasksService.updateVeilleResult(id, { status: 'saved' });
      retirer(id);
      toast.success('Gardé dans le projet');
    } catch {
      toast.error("Ça n'a pas marché, réessaie");
    }
  };

  const ecarter = async (id: number, raison: string) => {
    try {
      await cafeApi.ecarter(id, raison.trim());
      retirer(id);
      setPourquoi(null);
      toast.success(raison.trim() ? 'Écarté : la veille lira ta raison' : 'Écarté');
    } catch {
      // l'intercepteur affiche l'erreur
    }
  };

  const preparer = async (id: number, projet: string) => {
    setEnCours(id);
    try {
      const t = await cafeApi.preparer(id);
      if (['ready', 'created'].includes(t.statut.toLowerCase())) await tasksService.generateTask(t.tache_id);
      retirer(id);
      setVersionJournee((v) => v + 1);
      toast.success(`L'IA s'y met : la note arrivera dans ${projet}`);
    } catch {
      // l'intercepteur affiche l'erreur (ex. un autre travail en cours)
    } finally {
      setEnCours(null);
    }
  };

  const activer = async (cle: string) => {
    try {
      await cafeApi.activerModele(cle);
      toast.success('Veille activée : un premier passage est lancé');
      charger();
    } catch {
      // idem
    }
  };

  const actives = cafe?.veilles ?? [];
  const aActiver = cafe?.modeles.filter((m) => !m.actif) ?? [];

  return (
    <div className="min-h-screen bg-paper">
      <Navbar />
      <div className="flex">
        <Sidebar />
        <main className="flex-1 min-w-0 p-6 lg:p-10 max-w-4xl">
          <header className="mb-8">
            <p className="kicker">L'assistant</p>
            <h1 className="font-display text-4xl text-ink mt-1 flex items-center gap-3">
              <Coffee className="w-8 h-8 text-accent" /> Le café
            </h1>
            <div className="rule-strong mt-4" />
            {cafe && <p className="mt-4 text-ink-soft first-letter:uppercase">{cafe.date}</p>}
          </header>

          {!cafe ? <Loader /> : (
            <>
              <section>
                <p className="kicker mb-2">Ce matin</p>
                {cafe.veilles_du_jour.length === 0 ? (
                  cafe.pour_tes_projets.length === 0 && <p className="text-ink-soft">Pas de veille au café le {JOURS[cafe.jour]}.</p>
                ) : (
                  <>
                    <p className="text-sm text-ink-soft mb-3">
                      {cafe.veilles_du_jour.map((v) => v.nom).join(' · ')}
                      {cafe.veilles_du_jour.some((v) => v.en_preparation) && (
                        <span className="ml-2 inline-flex items-center gap-1 text-ink-faint">
                          <Loader2 className="w-3.5 h-3.5 animate-spin" /> en préparation
                        </span>
                      )}
                    </p>
                    {cafe.trouvailles.length === 0 ? (
                      <p className="text-ink-faint">Rien de retenu pour l'instant.</p>
                    ) : (
                      <ul className="divide-y divide-ink-line border-y border-ink-line">
                        {cafe.trouvailles.map((t) => (
                          <li key={t.id} className="py-3 flex gap-3">
                            {t.image && <img src={t.image} alt="" loading="lazy" className="w-16 h-16 object-cover shrink-0 border border-ink-line" />}
                            <div className="min-w-0">
                              {t.url ? (
                                <a href={t.url} target="_blank" rel="noreferrer" className="text-ink hover:text-accent inline-flex items-center gap-1">
                                  {t.titre} <ExternalLink className="w-3 h-3 shrink-0" />
                                </a>
                              ) : <span className="text-ink">{t.titre}</span>}
                              {t.resume && <p className="text-sm text-ink-soft mt-0.5">{court(t.resume)}</p>}
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                  </>
                )}
              </section>

              {cafe.pour_tes_projets.length > 0 && (
                <section className="mt-8">
                  <p className="kicker mb-2">Pour tes projets</p>
                  <ul className="divide-y divide-ink-line border-y border-ink-line">
                    {cafe.pour_tes_projets.map((t) => (
                      <li key={t.id} className="py-3 flex gap-3">
                        {t.image && <img src={t.image} alt="" loading="lazy" className="w-16 h-16 object-cover shrink-0 border border-ink-line" />}
                        <div className="min-w-0">
                          <p className="text-xs text-ink-faint">
                            <Link to={`/projects/${t.project_id}`} className="hover:text-accent">{t.projet}</Link>
                            {t.jours_sans_activite >= 14 && <> · en sommeil depuis {t.jours_sans_activite} jours</>}
                          </p>
                          {t.url ? (
                            <a href={t.url} target="_blank" rel="noreferrer" className="text-ink hover:text-accent inline-flex items-center gap-1">
                              {t.titre} <ExternalLink className="w-3 h-3 shrink-0" />
                            </a>
                          ) : <span className="text-ink">{t.titre}</span>}
                          {t.resume && <p className="text-sm text-ink-soft mt-0.5">{court(t.resume)}</p>}
                          {pourquoi?.id === t.id ? (
                            <form className="mt-2 space-y-2 text-sm"
                              onSubmit={(e) => { e.preventDefault(); ecarter(t.id, pourquoi.raison); }}>
                              <p className="text-ink-soft">Pourquoi ce n'est pas utile ? La veille s'en souviendra.</p>
                              <div className="flex flex-wrap gap-1.5">
                                {RAISONS.map((r) => (
                                  <button key={r} type="button" onClick={() => setPourquoi({ id: t.id, raison: r })}
                                    className={`px-2 py-0.5 border text-xs ${pourquoi.raison === r ? 'border-ink text-ink' : 'border-ink-line text-ink-soft hover:border-ink'}`}>
                                    {r}
                                  </button>
                                ))}
                              </div>
                              <input autoFocus value={pourquoi.raison} maxLength={300}
                                onChange={(e) => setPourquoi({ id: t.id, raison: e.target.value })}
                                placeholder="ou en quelques mots (facultatif)"
                                className="w-full px-2.5 py-1.5 bg-transparent border border-ink-line focus:border-ink outline-none" />
                              <div className="flex gap-2">
                                <button type="submit" className="px-2.5 py-1 border border-ink text-ink hover:bg-ink hover:text-paper">
                                  Écarter
                                </button>
                                <button type="button" onClick={() => setPourquoi(null)} className="px-2.5 py-1 text-ink-soft hover:text-ink">
                                  Annuler
                                </button>
                              </div>
                            </form>
                          ) : (
                            <div className="mt-2 flex flex-wrap gap-2 text-sm">
                              <button onClick={() => preparer(t.id, t.projet)} disabled={enCours !== null}
                                className="px-2.5 py-1 border border-ink bg-ink text-paper hover:opacity-90 disabled:opacity-50 inline-flex items-center gap-1.5">
                                {enCours === t.id && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                                Prépare-moi une note
                              </button>
                              <button onClick={() => garder(t.id)}
                                className="px-2.5 py-1 border border-ink text-ink hover:bg-ink hover:text-paper">
                                Garder pour {t.projet}
                              </button>
                              <button onClick={() => setPourquoi({ id: t.id, raison: '' })}
                                className="px-2.5 py-1 border border-ink-line text-ink-soft hover:border-ink hover:text-ink">
                                Pas utile
                              </button>
                              <Link to={`/projects/${t.project_id}`}
                                className="px-2.5 py-1 text-ink-soft hover:text-accent">
                                Ouvrir le projet →
                              </Link>
                            </div>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                  <p className="text-xs text-ink-faint mt-2">
                    Ce que les veilles de tes projets ont trouvé ces 3 derniers jours. La note est écrite par l'IA dans le projet ; garder l'y range ; écarter apprend à la veille ce qui ne t'intéresse pas.
                  </p>
                </section>
              )}

              {(cafe.trouvailles.length > 0 || cafe.pour_tes_projets.length > 0) && (
                <section className="mt-8">
                  <p className="kicker mb-2 flex items-center gap-1.5"><Lightbulb className="w-3.5 h-3.5" /> Idées pour la journée</p>
                  {idees === null ? (
                    <p className="text-ink-faint inline-flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" /> Le modèle lit tes trouvailles…</p>
                  ) : idees.length === 0 ? (
                    <p className="text-ink-faint">Pas d'idée tirée des trouvailles aujourd'hui.</p>
                  ) : (
                    <ul className="space-y-2">
                      {idees.map((i) => (
                        <li key={i.texte} className="text-ink">
                          {i.texte}
                          {i.projet_id && (
                            <Link to={`/projects/${i.projet_id}`} className="ml-2 text-xs text-accent hover:underline">{i.projet}</Link>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              )}

              <TaJournee key={versionJournee} />

              <section className="mt-12">
                <p className="kicker mb-1">Les veilles du café</p>
                <p className="text-sm text-ink-faint mb-3">Chacune a son jour : elle passe la veille au soir et t'attend le matin.</p>
                {actives.length > 0 && (
                  <ul className="divide-y divide-ink-line border-y border-ink-line">
                    {actives.map((v) => <LigneVeille key={v.id} veille={v} onChange={charger} />)}
                  </ul>
                )}
                {aActiver.length > 0 && (
                  <div className="mt-4 flex flex-wrap gap-2">
                    {aActiver.map((m) => (
                      <button key={m.cle} onClick={() => activer(m.cle)} title={m.description}
                              className="px-3 py-1.5 border border-ink-line text-sm text-ink hover:border-accent hover:text-accent">
                        + {m.nom} <span className="text-ink-faint">(le {JOURS[m.jour]})</span>
                      </button>
                    ))}
                  </div>
                )}
                <NouvelleVeille onCreee={charger} />
              </section>
            </>
          )}
        </main>
      </div>
    </div>
  );
};

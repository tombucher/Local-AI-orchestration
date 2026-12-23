/**
 * Les repères : des liens vers les projets et les tâches, avec leur état du moment.
 * Sous une réponse de la conversation, et en haut du café (« où l'outil travaille »).
 */

import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, FolderOpen, Loader2 } from 'lucide-react';
import { assistantApi } from '../../services/assistantApi';
import { usePolling } from '../../hooks/usePolling';
import { EnCeMoment as Moment, Repere } from '../../types/assistant.types';

const LigneRepere = ({ r }: { r: Repere }) => (
  <li>
    <Link to={r.type === 'projet' ? `/projects/${r.id}` : `/tasks/${r.id}`}
          className="group flex items-start gap-2 py-2 text-sm text-ink hover:text-accent">
      {r.actif ? <Loader2 className="w-3.5 h-3.5 mt-0.5 shrink-0 animate-spin text-accent" />
        : r.type === 'projet' ? <FolderOpen className="w-3.5 h-3.5 mt-0.5 shrink-0 text-ink-faint" /> : null}
      <span className="min-w-0 flex-1 leading-snug">
        {r.titre}
        <span className="block text-xs text-ink-faint">
          {[r.projet !== r.titre ? r.projet : '', r.etat].filter(Boolean).join(' · ')}
        </span>
      </span>
      <ArrowUpRight className="w-4 h-4 shrink-0 text-ink-faint group-hover:text-accent" />
    </Link>
  </li>
);

export const Reperes = ({ liens }: { liens: Repere[] }) => (
  <ul className="mt-2 border-y border-ink-line divide-y divide-ink-line">
    {liens.map((r) => <LigneRepere key={`${r.type}-${r.id}-${r.titre}`} r={r} />)}
  </ul>
);

const Groupe = ({ titre, liens }: { titre: string; liens: Repere[] }) =>
  liens.length === 0 ? null : (
    <div className="mb-4">
      <p className="kicker">{titre}</p>
      <Reperes liens={liens} />
    </div>
  );

/** En haut du café : où l'outil travaille, ce qu'il y a à voir, ce qu'il propose */
export const EnCeMoment = () => {
  const [moment, setMoment] = useState<Moment | null>(null);
  const charger = useCallback(async () => {
    try {
      setMoment(await assistantApi.reperes());
    } catch {
      // le prochain passage réessaie
    }
  }, []);
  usePolling(charger, moment?.en_cours.length ? 6000 : 30000);
  useEffect(() => {
    window.addEventListener('atelier-ouverture', charger);
    return () => window.removeEventListener('atelier-ouverture', charger);
  }, [charger]);
  if (!moment) return null;
  return (
    <section>
      {moment.en_cours.length === 0
        ? <p className="mb-4 text-sm text-ink-faint">Rien en cours en ce moment.</p>
        : <Groupe titre="J'y travaille" liens={moment.en_cours} />}
      <Groupe titre="À voir" liens={moment.a_voir} />
      <Groupe titre="Je te propose" liens={moment.propositions} />
    </section>
  );
};

/**
 * Le café : la petite fenêtre de l'app « Atelier » dans la barre des menus.
 * Ce n'est pas l'atelier en plus étroit (24/12) : il dit où l'outil travaille, ce
 * qu'il y a à voir, propose un prochain pas, et emmène au bon endroit. On peut lui
 * demander « où est ce projet ? » ; le travail et le fil entier sont dans l'atelier.
 * Les liens vers le reste de l'outil s'ouvrent dans le navigateur (l'app
 * s'en charge).
 */

import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Coffee } from 'lucide-react';
import { EnCeMoment } from '../components/assistant/Reperes';
import { TaJournee } from '../components/assistant/TaJournee';
import { cafeApi } from '../services/cafeApi';
import { Cafe } from '../types/cafe.types';

/** L'app garde la même page en mémoire pendant des jours : au-delà, on repart de la page à jour */
const PAGE_VIEILLE = 60 * 60 * 1000;

export const Conversation = () => {
  const [cafe, setCafe] = useState<Cafe | null>(null);
  const [version, setVersion] = useState(0);
  const chargee = useRef(Date.now());

  useEffect(() => {
    cafeApi.lire().then(setCafe).catch(() => undefined);
  }, [version]);

  // L'app rouvre la fenêtre : on rafraîchit si la page date de plus de 2 min. Une page
  // vieille se recharge en entier (24/12 : le café montrait encore l'ancienne version),
  // sauf s'il a commencé à écrire ou attend une réponse.
  const nee = useRef(Date.now());
  useEffect(() => {
    const ouverture = () => {
      if (Date.now() - nee.current > PAGE_VIEILLE && !document.querySelector('[data-occupe="true"]')) {
        window.location.reload();
        return;
      }
      if (Date.now() - chargee.current > 2 * 60 * 1000) {
        chargee.current = Date.now();
        setVersion((v) => v + 1);
      }
    };
    window.addEventListener('atelier-ouverture', ouverture);
    return () => window.removeEventListener('atelier-ouverture', ouverture);
  }, []);

  // Un lien vers le reste de l'outil s'ouvre à côté (dans le navigateur, depuis l'app)
  useEffect(() => {
    const clic = (e: MouseEvent) => {
      const lien = (e.target as HTMLElement).closest('a');
      if (!lien?.href) return;
      const url = new URL(lien.href, window.location.href);
      if (url.pathname === '/conversation') return;
      e.preventDefault();
      e.stopPropagation();
      window.open(url.href, '_blank');
    };
    document.addEventListener('click', clic, true);
    return () => document.removeEventListener('click', clic, true);
  }, []);

  const aujourdhui = new Date().toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' });
  return (
    <div className="min-h-screen bg-paper px-5 pt-4">
      <header className="flex items-baseline justify-between border-b border-ink-line pb-2 mb-4">
        <h1 className="font-display text-xl text-ink">Atelier</h1>
        <span className="text-xs text-ink-faint first-letter:uppercase">{aujourdhui}</span>
      </header>
      {cafe && (cafe.trouvailles.length > 0 || cafe.pour_tes_projets.length > 0) && (
        <Link to="/assistant" className="mb-4 flex items-center gap-2 text-sm text-ink-soft hover:text-accent">
          <Coffee className="w-4 h-4 shrink-0" />
          <span>
            Le café :{' '}
            {[
              cafe.trouvailles.length > 0 && `${cafe.trouvailles.length} trouvaille${cafe.trouvailles.length > 1 ? 's' : ''}`,
              cafe.pour_tes_projets.length > 0 &&
                `pour ${[...new Set(cafe.pour_tes_projets.map((t) => t.projet))].join(', ')}`,
            ].filter(Boolean).join(' · ')}
          </span>
        </Link>
      )}
      <EnCeMoment />
      <TaJournee key={version} compact />
    </div>
  );
};

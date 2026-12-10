// Atelier : l'icône dans la barre des menus (lot 3) et le pont avec Calendrier.
//
// L'orchestrateur tourne derrière, dans Docker ; Tom ne voit qu'une
// conversation. Un clic sur l'icône ouvre la page /conversation du frontend
// dans une petite fenêtre.
//
// Le pont avec Calendrier : le backend tourne dans Docker et ne peut pas lire Calendrier : ce petit
// serveur, lancé par atelier.command, le fait pour lui. Il n'écoute que sur le
// Mac lui-même (127.0.0.1) et exige le jeton CALENDRIER_TOKEN de .env.
//
//   GET  /etat                      → {"acces": "autorise" | "a_demander" | "refuse"}
//   GET  /evenements?jour=AAAA-MM-JJ → les événements du jour, tous calendriers
//   POST /evenements {titre, debut, fin, notes} → écrit dans le calendrier « Atelier »
//
// Il n'écrit QUE dans « Atelier » (créé au besoin) : on peut le masquer ou le
// supprimer sans toucher aux autres. Il ne modifie ni ne supprime rien.
//
// Compilation (atelier.command s'en charge) :
//   swiftc -O -swift-version 5 Atelier.swift -o build/Atelier.app/Contents/MacOS/Atelier \
//     -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker Info.plist

import AppKit
import EventKit
import Foundation
import Network
import ServiceManagement
import WebKit

let NOM_DU_CALENDRIER = "Atelier"
let VERSION = 2   // lancer.sh remplace une app plus ancienne qui tourne encore
let magasin = EKEventStore()
let file = DispatchQueue(label: "atelier.calendrier")
let iso: ISO8601DateFormatter = {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime]
    f.timeZone = TimeZone.current
    return f
}()

func journal(_ s: String) {
    FileHandle.standardError.write(("[calendrier] " + s + "\n").data(using: .utf8)!)
}

// MARK: - Accès

func etatDeLAcces() -> String {
    switch EKEventStore.authorizationStatus(for: .event) {
    case .fullAccess, .authorized: return "autorise"
    case .notDetermined: return "a_demander"
    default: return "refuse"   // refusé, restreint, ou écriture seule
    }
}

// MARK: - Lecture et écriture

func evenements(du jour: String) throws -> [[String: Any]] {
    let lecteur = DateFormatter()
    lecteur.dateFormat = "yyyy-MM-dd"
    lecteur.timeZone = TimeZone.current
    guard let debut = lecteur.date(from: jour) else { throw Erreur.requete("jour illisible") }
    let fin = Calendar.current.date(byAdding: .day, value: 1, to: debut)!
    magasin.refreshSourcesIfNecessary()
    let predicat = magasin.predicateForEvents(withStart: debut, end: fin, calendars: nil)
    return magasin.events(matching: predicat)
        .sorted { $0.startDate < $1.startDate }
        .map { e in [
            "id": e.calendarItemIdentifier,
            "titre": e.title ?? "",
            "debut": iso.string(from: e.startDate),
            "fin": iso.string(from: e.endDate),
            "journee_entiere": e.isAllDay,
            "calendrier": e.calendar.title,
            "lieu": e.location ?? "",
        ] }
}

func calendrierAtelier() throws -> EKCalendar {
    if let c = magasin.calendars(for: .event).first(where: { $0.title == NOM_DU_CALENDRIER }) {
        return c
    }
    // iCloud s'il existe (visible sur l'iPhone aussi), sinon la source par défaut, sinon « Sur mon Mac »
    let sources = magasin.sources
    let source = sources.first(where: { $0.sourceType == .calDAV && $0.title == "iCloud" })
        ?? magasin.defaultCalendarForNewEvents?.source
        ?? sources.first(where: { $0.sourceType == .local })
    guard let source else { throw Erreur.calendrier("aucune source de calendrier") }
    let c = EKCalendar(for: .event, eventStore: magasin)
    c.title = NOM_DU_CALENDRIER
    c.source = source
    try magasin.saveCalendar(c, commit: true)
    journal("calendrier « \(NOM_DU_CALENDRIER) » créé dans \(source.title)")
    return c
}

func inscrire(_ corps: [String: Any]) throws -> [String: Any] {
    guard let titre = corps["titre"] as? String, !titre.isEmpty,
          let debutTexte = corps["debut"] as? String, let debut = iso.date(from: debutTexte),
          let finTexte = corps["fin"] as? String, let fin = iso.date(from: finTexte), fin > debut
    else { throw Erreur.requete("titre, debut et fin (ISO 8601) requis, fin après debut") }
    let e = EKEvent(eventStore: magasin)
    e.calendar = try calendrierAtelier()
    e.title = String(titre.prefix(200))
    e.startDate = debut
    e.endDate = fin
    if let notes = corps["notes"] as? String, !notes.isEmpty { e.notes = String(notes.prefix(2000)) }
    try magasin.save(e, span: .thisEvent, commit: true)
    return ["id": e.calendarItemIdentifier]
}

enum Erreur: Error {
    case requete(String)
    case calendrier(String)
}

// MARK: - HTTP minimal

struct Requete {
    let methode: String
    let chemin: String
    let requete: [String: String]
    let entetes: [String: String]
    let corps: Data
}

func analyser(_ donnees: Data) -> (Requete?, Bool) {
    guard let fin = donnees.range(of: Data("\r\n\r\n".utf8)) else { return (nil, false) }
    let tete = String(decoding: donnees[..<fin.lowerBound], as: UTF8.self)
    var lignes = tete.components(separatedBy: "\r\n")
    let premiere = lignes.removeFirst().split(separator: " ")
    guard premiere.count >= 2 else { return (nil, true) }
    var entetes: [String: String] = [:]
    for l in lignes {
        if let i = l.firstIndex(of: ":") {
            entetes[l[..<i].lowercased()] = l[l.index(after: i)...].trimmingCharacters(in: .whitespaces)
        }
    }
    let longueur = Int(entetes["content-length"] ?? "0") ?? 0
    let corps = donnees[fin.upperBound...]
    if corps.count < longueur { return (nil, false) }
    let url = URLComponents(string: String(premiere[1]))
    var requete: [String: String] = [:]
    for q in url?.queryItems ?? [] { requete[q.name] = q.value ?? "" }
    return (Requete(methode: String(premiere[0]), chemin: url?.path ?? "/", requete: requete,
                    entetes: entetes, corps: Data(corps.prefix(longueur))), true)
}

func repondre(_ connexion: NWConnection, _ code: Int, _ objet: Any) {
    let corps = (try? JSONSerialization.data(withJSONObject: objet)) ?? Data("{}".utf8)
    let statut = [200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
                  404: "Not Found", 500: "Internal Server Error"][code] ?? "OK"
    var reponse = Data("HTTP/1.1 \(code) \(statut)\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: \(corps.count)\r\nConnection: close\r\n\r\n".utf8)
    reponse.append(corps)
    connexion.send(content: reponse, completion: .contentProcessed { _ in connexion.cancel() })
}

func traiter(_ r: Requete, jeton: String) -> (Int, Any) {
    guard r.entetes["x-atelier-token"] == jeton else { return (401, ["erreur": "jeton manquant ou faux"]) }
    if r.methode == "GET" && r.chemin == "/etat" {
        return (200, ["acces": etatDeLAcces(), "calendrier": NOM_DU_CALENDRIER, "app": "atelier", "version": VERSION])
    }
    guard etatDeLAcces() == "autorise" else {
        return (403, ["erreur": "accès à Calendrier non accordé", "acces": etatDeLAcces()])
    }
    do {
        switch (r.methode, r.chemin) {
        case ("GET", "/evenements"):
            return (200, ["evenements": try evenements(du: r.requete["jour"] ?? "")])
        case ("POST", "/evenements"):
            guard let corps = try JSONSerialization.jsonObject(with: r.corps) as? [String: Any] else {
                return (400, ["erreur": "corps JSON attendu"])
            }
            return (200, try inscrire(corps))
        default:
            return (404, ["erreur": "inconnu"])
        }
    } catch Erreur.requete(let m) {
        return (400, ["erreur": m])
    } catch {
        return (500, ["erreur": "\(error)"])
    }
}

func recevoir(_ connexion: NWConnection, _ tampon: Data, jeton: String) {
    connexion.receive(minimumIncompleteLength: 1, maximumLength: 65536) { donnees, _, fini, erreur in
        var tampon = tampon
        if let donnees { tampon.append(donnees) }
        if tampon.count > 1_000_000 { repondre(connexion, 400, ["erreur": "trop gros"]); return }
        let (requete, complete) = analyser(tampon)
        if let requete {
            file.async {
                let (code, objet) = traiter(requete, jeton: jeton)
                repondre(connexion, code, objet)
            }
        } else if complete || fini || erreur != nil {
            repondre(connexion, 400, ["erreur": "requête illisible"])
        } else {
            recevoir(connexion, tampon, jeton: jeton)
        }
    }
}

// MARK: - L'icône dans la barre des menus

/// Un clic : la conversation, dans une petite fenêtre. Clic droit : le menu.
/// La page affichée est /conversation du frontend ; tout lien vers le reste
/// de l'outil s'ouvre dans le navigateur.
final class Barre: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    let adresse: URL
    var item: NSStatusItem!
    let fenetre = NSPopover()
    var vue: WKWebView!

    init(adresse: URL) { self.adresse = adresse }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.mainMenu = menuEdition()   // sans lui, ni copier ni coller dans le champ
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()   // la connexion est gardée d'une fois sur l'autre
        vue = WKWebView(frame: NSRect(x: 0, y: 0, width: 420, height: 640), configuration: config)
        vue.navigationDelegate = self
        vue.uiDelegate = self
        vue.load(URLRequest(url: adresse))
        let controleur = NSViewController()
        controleur.view = vue
        fenetre.contentViewController = controleur
        fenetre.contentSize = NSSize(width: 420, height: 640)
        fenetre.behavior = .transient
        fenetre.animates = false

        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let bouton = item.button {
            bouton.image = NSImage(systemSymbolName: "cup.and.saucer", accessibilityDescription: "Atelier")
            bouton.action = #selector(clic(_:))
            bouton.target = self
            bouton.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
    }

    func menuEdition() -> NSMenu {
        let principal = NSMenu()
        let app = NSMenuItem()
        app.submenu = NSMenu()
        app.submenu?.addItem(withTitle: "Quitter Atelier", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let edition = NSMenuItem()
        edition.submenu = NSMenu(title: "Édition")
        for (titre, action, touche) in [("Annuler", "undo:", "z"), ("Couper", "cut:", "x"), ("Copier", "copy:", "c"),
                                        ("Coller", "paste:", "v"), ("Tout sélectionner", "selectAll:", "a")] {
            edition.submenu?.addItem(withTitle: titre, action: Selector(action), keyEquivalent: touche)
        }
        principal.addItem(app)
        principal.addItem(edition)
        return principal
    }

    @objc func clic(_ bouton: NSStatusBarButton) {
        if NSApp.currentEvent?.type == .rightMouseUp { montrerLeMenu(); return }
        if fenetre.isShown { fenetre.performClose(nil); return }
        NSApp.activate(ignoringOtherApps: true)
        fenetre.show(relativeTo: bouton.bounds, of: bouton, preferredEdge: .minY)
        fenetre.contentViewController?.view.window?.makeKey()
        // La page se met à jour si elle date un peu (nouvelle journée, bilan du soir…)
        vue.evaluateJavaScript("window.dispatchEvent(new Event('atelier-ouverture'))")
    }

    func montrerLeMenu() {
        let menu = NSMenu()
        menu.addItem(withTitle: "Ouvrir l'atelier complet", action: #selector(ouvrirLAtelier), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Recharger la conversation", action: #selector(recharger), keyEquivalent: "").target = self
        menu.addItem(.separator())
        let session = menu.addItem(withTitle: "Ouvrir à l'ouverture de session", action: #selector(basculerSession), keyEquivalent: "")
        session.target = self
        session.state = SMAppService.mainApp.status == .enabled ? .on : .off
        menu.addItem(withTitle: "Calendrier : \(texteDeLAcces())", action: nil, keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quitter Atelier", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
        item.menu = menu
        item.button?.performClick(nil)
        item.menu = nil
    }

    func texteDeLAcces() -> String {
        switch etatDeLAcces() {
        case "autorise": return "accès accordé"
        case "a_demander": return "accès à demander"
        default: return "accès refusé (Réglages Système)"
        }
    }

    @objc func ouvrirLAtelier() {
        if let racine = URL(string: "/assistant", relativeTo: adresse) { NSWorkspace.shared.open(racine.absoluteURL) }
    }

    @objc func recharger() { vue.load(URLRequest(url: adresse)) }

    @objc func basculerSession() {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            journal("ouverture de session : \(error.localizedDescription)")
            SMAppService.openSystemSettingsLoginItems()
        }
    }

    /// Les liens qui sortent de la conversation s'ouvrent dans le navigateur
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, action.navigationType == .linkActivated,
           !(url.host == adresse.host && ["/conversation", "/login"].contains(url.path)) {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }
}

// MARK: - Démarrage

let env = ProcessInfo.processInfo.environment
guard let jeton = env["CALENDRIER_TOKEN"], jeton.count >= 16 else {
    journal("CALENDRIER_TOKEN absent ou trop court (16 caractères au moins)")
    exit(1)
}
let port = NWEndpoint.Port(rawValue: UInt16(env["CALENDRIER_PORT"] ?? "8765") ?? 8765)!
let adresse = URL(string: env["ATELIER_URL"] ?? "http://localhost:5173/conversation")!

let parametres = NWParameters.tcp
parametres.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: port)
parametres.allowLocalEndpointReuse = true
let ecoute = try NWListener(using: parametres)
ecoute.newConnectionHandler = { connexion in
    connexion.start(queue: .global())
    recevoir(connexion, Data(), jeton: jeton)
}
ecoute.stateUpdateHandler = { etat in
    switch etat {
    case .ready: journal("à l'écoute sur 127.0.0.1:\(port) — accès à Calendrier : \(etatDeLAcces())")
    case .failed(let e): journal("échec : \(e)"); exit(1)
    default: break
    }
}
ecoute.start(queue: .global())

// Au premier lancement, macOS affiche la demande d'accès à Calendrier
if etatDeLAcces() == "a_demander" {
    magasin.requestFullAccessToEvents { accorde, _ in
        journal(accorde ? "accès à Calendrier accordé" : "accès à Calendrier refusé")
    }
}

let application = NSApplication.shared
let barre = Barre(adresse: adresse)
application.delegate = barre
application.setActivationPolicy(.accessory)
application.run()

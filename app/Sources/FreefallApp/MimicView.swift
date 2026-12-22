import SwiftUI
import AppKit

struct MimicView: View {
    @ObservedObject var m: Mimic
    @ViewState private var removing = false
    private let gold = Color(red:0.91,green:0.76,blue:0.38)
    private let card = Color.white.opacity(0.055)
    var body: some View {
        VStack(alignment:.leading,spacing:11) {
            HStack(spacing:10) {
                RavenMark(size:34)
                VStack(alignment:.leading,spacing:2) {
                    Text("KOREV VOX").font(.caption.bold()).tracking(2).foregroundStyle(gold)
                    Text("MIMIC").font(.title2.bold())
                }
                Spacer()
                Circle().fill(m.busy ? Color.red : gold).frame(width:8,height:8)
                Text(m.phase == .observing ? "Observation" : m.phase == .playing ? "Lecture" : "En local").font(.callout.weight(.medium))
            }
            Divider()
            HStack {
                Menu {
                    Button("Nouvelle procédure") { m.clear() }
                    ForEach(m.library) { r in
                        Button("\(r.name) · \(r.app) · \(r.steps.count)") { m.load(r) }
                    }
                } label: { Label("Bibliothèque (\(m.library.count))",systemImage:"books.vertical") }
                Button { m.clear() } label: { Image(systemName:"plus") }.help("Nouvelle procédure")
                Button { removing = true } label: { Image(systemName:"trash") }
                    .disabled(m.selected == nil).help("Supprimer la procédure enregistrée")
            }.disabled(m.busy)
            HStack {
                Menu {
                    Button("Atelier de test") { m.bundle = Mimic.practice }
                    Divider()
                    ForEach(m.choices,id:\.processIdentifier) { app in
                        Button(app.localizedName ?? "") { m.bundle = app.bundleIdentifier ?? "" }
                    }
                } label: { Label(m.applicationName,systemImage:m.exercise ? "plus.forwardslash.minus" : "macwindow") }
                Button { m.refresh() } label: { Image(systemName:"arrow.clockwise") }.help("Actualiser les applications")
            }.disabled(m.busy || !m.steps.isEmpty)
            if m.exercise {
                HStack {
                    Text("\(m.count)").font(.title.bold().monospacedDigit()).foregroundStyle(gold).minimumScaleFactor(0.55).lineLimit(1)
                    Spacer()
                    ForEach(Mimic.keys,id:\.self) { key in
                        Button(key == "Remise à zéro" ? "C" : key) { m.practice(key) }.help(key)
                    }
                }.padding(12).background(card,in:RoundedRectangle(cornerRadius:12)).disabled(m.phase == .playing)
            } else {
                Text("Clics simples sur des boutons nommés. Le clavier, le défilement ou un changement d’app arrêtent la session.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
            }
            HStack {
                Text("ÉTAPES").tracking(1.3).font(.caption.bold()).foregroundStyle(gold)
                Spacer()
                Text(m.phase == .playing ? "\(m.index) / \(m.steps.count)" : "\(m.steps.count) / 60").monospacedDigit().foregroundStyle(.secondary)
                if !m.busy && !m.steps.isEmpty {
                    Button("Retirer la dernière") { m.steps.removeLast(); m.selected = nil; m.index = 0 }.buttonStyle(.link)
                }
            }
            ScrollViewReader { proxy in
                ScrollView {
                    if m.steps.isEmpty {
                        VStack(spacing:8) {
                            Image(systemName:"cursorarrow.click.2").font(.title).foregroundStyle(gold)
                            Text(m.busy ? "En attente du premier clic" : "Montrez une suite de clics à Vox").font(.headline)
                            Text("Les étapes apparaîtront ici.").foregroundStyle(.secondary)
                        }.frame(maxWidth:.infinity).padding(.top,30)
                    }
                    ForEach(m.steps.indices,id:\.self) { i in
                        let step = m.steps[i]
                        HStack {
                            Text(String(format:"%02d",i+1)).monospacedDigit().foregroundStyle(gold)
                            Text(step.label).lineLimit(2)
                            Spacer()
                            if i < m.index { Image(systemName:"checkmark.circle.fill").foregroundStyle(.green) }
                            else { Text(String(format:"%.1f s",step.delay)).font(.caption.monospacedDigit()).foregroundStyle(.secondary) }
                        }.padding(9).background(m.phase == .playing && i == m.index ? gold.opacity(0.16) : .clear,in:RoundedRectangle(cornerRadius:7)).id(i)
                    }
                }.padding(5).background(card,in:RoundedRectangle(cornerRadius:12))
                .onChange(of:m.steps.count) { _,n in if n > 0 { proxy.scrollTo(n-1) } }
                .onChange(of:m.index) { _,n in proxy.scrollTo(min(n,m.steps.count-1)) }
            }
            Text(m.message).font(.callout).foregroundStyle(gold).lineLimit(3).fixedSize(horizontal:false,vertical:true)
            if !m.busy {
                HStack {
                    TextField("Nom de la procédure",text:$m.name).textFieldStyle(.roundedBorder)
                    Button("Enregistrer") { m.save() }.disabled(m.steps.isEmpty || m.name.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty || m.selected != nil)
                }.onChange(of:m.name) { _,v in if m.library.first(where: { $0.id == m.selected })?.name != v { m.selected = nil } }
                HStack {
                    Button { m.start(.observing) } label: { Label("Observer",systemImage:"record.circle").frame(maxWidth:.infinity) }
                        .disabled(!m.steps.isEmpty)
                    Button { m.confirm = true } label: { Label("Reproduire",systemImage:"play.fill").frame(maxWidth:.infinity) }
                        .disabled(m.steps.isEmpty)
                }.controlSize(.large).buttonStyle(MimicAction())
            } else {
                if m.phase == .playing && !m.automatic && m.steps.indices.contains(m.index) {
                    Button("Valider · " + m.steps[m.index].label) { m.next() }.controlSize(.large)
                }
                Button(role:.destructive) { m.stop("Arrêt demandé. Vérifiez les étapes.") } label: {
                    Label("Arrêter  ·  Échap",systemImage:"stop.fill").frame(maxWidth:.infinity)
                }.buttonStyle(.borderedProminent).tint(.red).controlSize(.large)
            }
            Text("Stockage local · Aucun texte saisi ni image capturés").font(.caption).foregroundStyle(.secondary)
        }.padding(18).frame(width:410,height:610)
        .background(Color(red:0.065,green:0.075,blue:0.09)).environment(\.colorScheme,.dark)
        .alert("Reproduire dans \(m.applicationName) ?",isPresented:$m.confirm) {
            Button("Annuler",role:.cancel) {}
            Button("Démarrer") { m.start(.playing) }
        } message: {
            Text(m.automatic ? "Les \(m.steps.count) actions vont s’exécuter automatiquement. Vérifiez l’état initial. Échap interrompt la lecture." : "Chaque clic sera réel et nécessitera votre validation. Vérifiez la fenêtre et son contenu avant chaque action.")
        }
        .alert("Supprimer cette procédure du Mac ?",isPresented:$removing) {
            Button("Annuler",role:.cancel) {}
            Button("Supprimer",role:.destructive) {
                m.persist(m.library.filter { $0.id != m.selected })
                if !m.library.contains(where: { $0.id == m.selected }) { m.clear() }
            }
        }
    }
}

private struct MimicAction: ButtonStyle {
    @Environment(\.isEnabled) var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.headline)
            .foregroundStyle(enabled ? Color.black : Color.secondary)
            .frame(height: 35)
            .background(enabled ? Color(red:0.90,green:0.74,blue:0.34) : Color.white.opacity(0.07),
                        in: RoundedRectangle(cornerRadius:9))
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

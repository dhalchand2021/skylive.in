import FreefallClient
import FreefallCore
import SwiftUI

/// Fetches and caches the live OpenRouter model list for Settings and Onboarding.
@MainActor
final class OpenRouterCatalogStore: ObservableObject {
    static let shared = OpenRouterCatalogStore()

    @Published private(set) var models: [ModelOption] = []
    @Published private(set) var loading = false
    @Published private(set) var error: String?

    func loadIfNeeded(force: Bool = false) {
        guard force || (models.isEmpty && !loading) else { return }
        loading = true
        error = nil

        Task {
            var req = URLRequest(url: ModelCatalog.openRouterEndpoint, timeoutInterval: 12)
            req.setValue("application/json", forHTTPHeaderField: "Accept")
            do {
                let (data, resp) = try await URLSession.shared.data(for: req)
                guard let http = resp as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
                    throw URLError(.badServerResponse)
                }
                let parsed = try ModelCatalog.parseOpenRouterJSON(data)
                self.models = parsed
                self.loading = false
            } catch {
                self.error = "Offline or unreachable. Showing presets and custom ID entry."
                self.loading = false
            }
        }
    }
}

/// Full-width model selector button opening a searchable catalogue popover.
struct ModelSelectorButton: View {
    let provider: String
    @Binding var model: String
    var label: String = "Model"
    var onSelect: () -> Void = {}

    @ObservedObject private var catalog = OpenRouterCatalogStore.shared
    @State private var open = false
    @State private var query = ""
    @State private var visionOnly = true
    @State private var highlightedIndex: Int? = nil
    @FocusState private var searchFocused: Bool

    private var isOpenRouter: Bool { provider.lowercased() == "openrouter" }

    private var sourceModels: [ModelOption] {
        if isOpenRouter && !catalog.models.isEmpty {
            return catalog.models
        }
        return ModelCatalog.curatedPresets(for: provider)
    }

    private var filtered: [ModelOption] {
        ModelCatalog.filter(sourceModels, query: query, visionOnly: isOpenRouter ? visionOnly : false)
    }

    private var visionCount: Int {
        sourceModels.filter { $0.supportsVision && !$0.isBatchVariant }.count
    }

    private var allCount: Int {
        sourceModels.filter { !$0.isBatchVariant }.count
    }

    private var trimmedQuery: String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var displayModel: String {
        let m = model.trimmingCharacters(in: .whitespacesAndNewlines)
        return m.isEmpty ? BrainLaunch.provider(named: provider).defaultModel : m
    }

    private var searchPlaceholder: String {
        if isOpenRouter {
            return "Search \(allCount) OpenRouter models or type custom ID"
        }
        return "Filter presets or enter custom ID"
    }

    var body: some View {
        Button {
            if isOpenRouter { catalog.loadIfNeeded() }
            open.toggle()
        } label: {
            HStack(spacing: 8) {
                Text(displayModel)
                    .font(T.mono)
                    .foregroundStyle(P.ink)
                    .multilineTextAlignment(.leading)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(P.ink3)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surface))
            .overlay(
                RoundedRectangle(cornerRadius: Theme.Radius.field)
                    .stroke(open ? P.canopy.opacity(0.6) : P.hairlineStrong, lineWidth: open ? 1.5 : 0.5)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Choose or search models")
        .accessibilityLabel(label)
        .accessibilityValue(displayModel)
        .accessibilityHint("Choose or search models")
        .popover(isPresented: $open, arrowEdge: .bottom) {
            popoverBody
        }
        .onAppear {
            if isOpenRouter { catalog.loadIfNeeded() }
        }
        .onChange(of: provider) { _, next in
            if next.lowercased() == "openrouter" { catalog.loadIfNeeded() }
        }
    }

    private var popoverBody: some View {
        ScrollViewReader { proxy in
            VStack(spacing: 0) {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 12))
                        .foregroundStyle(P.ink3)
                        .accessibilityHidden(true)
                    TextField(searchPlaceholder, text: $query)
                        .textFieldStyle(.plain)
                        .font(T.body)
                        .foregroundStyle(P.ink)
                        .focused($searchFocused)
                        .accessibilityLabel("Search models")
                        .onSubmit { submitSearch() }
                    if !query.isEmpty {
                        IconButton(symbol: "xmark.circle.fill", label: "Clear search", tint: P.ink3) {
                            query = ""
                        }
                    }
                }
                .padding(.leading, 10)
                .padding(.trailing, 4)
                .frame(height: 36)
                .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.field).stroke(P.hairline, lineWidth: 0.5))
                .padding(.horizontal, 12)
                .padding(.top, 12)
                .padding(.bottom, 8)

                if isOpenRouter {
                    HStack(spacing: 6) {
                        filterChip(title: "Vision (\(visionCount))", active: visionOnly) { visionOnly = true }
                        filterChip(title: "All (\(allCount))", active: !visionOnly) { visionOnly = false }
                        Spacer()
                        if catalog.loading {
                            ProgressView().controlSize(.mini)
                                .frame(width: 32, height: 32)
                                .accessibilityLabel("Loading models")
                        } else {
                            IconButton(symbol: "arrow.clockwise", label: "Refresh OpenRouter models") {
                                catalog.loadIfNeeded(force: true)
                            }
                        }
                    }
                    .padding(.horizontal, 12)
                    .padding(.bottom, 8)

                    if let err = catalog.error {
                        InlineNotice(message: err, actionTitle: "Try again", action: {
                            catalog.loadIfNeeded(force: true)
                        })
                        .padding(.horizontal, 12)
                        .padding(.bottom, 6)
                    }
                }

                Divider().overlay(P.hairline)

                ScrollView {
                    LazyVStack(spacing: 2) {
                        if filtered.isEmpty {
                            Text("No matching models")
                                .font(T.callout)
                                .foregroundStyle(P.ink3)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 28)
                        } else {
                            ForEach(Array(filtered.enumerated()), id: \.element.id) { index, option in
                                modelRow(option, highlighted: highlightedIndex == index)
                                    .id(option.id)
                            }
                        }
                    }
                    .padding(8)
                }

                if !trimmedQuery.isEmpty && !filtered.contains(where: { $0.id.caseInsensitiveCompare(trimmedQuery) == .orderedSame }) {
                    Divider().overlay(P.hairline)
                    Button { select(trimmedQuery) } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "arrow.turn.down.left")
                                .font(.system(size: 11))
                                .foregroundStyle(P.canopyText)
                                .accessibilityHidden(true)
                            Text("Use custom ID: \(trimmedQuery)")
                                .font(T.mono)
                                .foregroundStyle(P.ink)
                                .lineLimit(1)
                                .truncationMode(.middle)
                            Spacer()
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .frame(width: 440, height: 390)
            .background(P.surface)
            .onExitCommand { open = false }
            .onKeyPress(.downArrow) {
                moveHighlight(by: 1, proxy: proxy)
                return .handled
            }
            .onKeyPress(.upArrow) {
                moveHighlight(by: -1, proxy: proxy)
                return .handled
            }
            .onKeyPress(.return) {
                submitSearch()
                return .handled
            }
            .onChange(of: query) { _, _ in
                highlightedIndex = filtered.isEmpty ? nil : 0
            }
            .onChange(of: visionOnly) { _, _ in
                highlightedIndex = filtered.isEmpty ? nil : 0
            }
            .onAppear {
                query = ""
                searchFocused = true
                highlightedIndex = filtered.firstIndex(where: { $0.id == model }) ?? (filtered.isEmpty ? nil : 0)
                if isOpenRouter { catalog.loadIfNeeded() }
            }
        }
    }

    private func filterChip(title: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(T.label)
                .foregroundStyle(active ? P.canopyText : P.ink2)
                .padding(.horizontal, 10)
                .frame(height: 32)
                .background(Capsule().fill(active ? P.canopySoft : P.surfaceSunken))
                .overlay(Capsule().stroke(active ? P.canopy.opacity(0.45) : P.hairline, lineWidth: 0.5))
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(title)
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    private func modelRow(_ option: ModelOption, highlighted: Bool = false) -> some View {
        let selected = option.id == model
        return Button { select(option.id) } label: {
            HStack(alignment: .center, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(option.displayName)
                            .font(selected ? T.label : T.callout)
                            .foregroundStyle(P.ink)
                            .lineLimit(1)
                        if isOpenRouter && !visionOnly && option.supportsVision {
                            Text("Vision")
                                .font(T.caption)
                                .foregroundStyle(P.canopyText)
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1)
                                .background(Capsule().fill(P.canopySoft))
                        }
                    }
                    Text(option.id)
                        .font(T.mono)
                        .foregroundStyle(P.ink2)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                Spacer(minLength: 6)
                if !option.subtitle.isEmpty {
                    Text(option.subtitle)
                        .font(T.caption)
                        .foregroundStyle(P.ink3)
                        .lineLimit(1)
                }
                if selected {
                    Image(systemName: "checkmark")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(P.canopyText)
                        .accessibilityHidden(true)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: Theme.Radius.row)
                    .fill(selected ? P.canopySoft : (highlighted ? P.surfaceSunken : Color.clear))
            )
            .overlay(
                RoundedRectangle(cornerRadius: Theme.Radius.row)
                    .stroke(highlighted ? P.canopy.opacity(0.6) : Color.clear, lineWidth: 1)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(option.displayName)
        .accessibilityValue(option.id)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func moveHighlight(by delta: Int, proxy: ScrollViewProxy) {
        guard !filtered.isEmpty else {
            highlightedIndex = nil
            return
        }
        let current = highlightedIndex ?? (delta > 0 ? -1 : filtered.count)
        let next = min(max(current + delta, 0), filtered.count - 1)
        highlightedIndex = next
        withAnimation(Theme.Motion.reduce ? nil : Theme.Motion.snappy) {
            proxy.scrollTo(filtered[next].id, anchor: .center)
        }
    }

    private func select(_ id: String) {
        model = id
        onSelect()
        open = false
    }

    private func submitSearch() {
        if let idx = highlightedIndex, filtered.indices.contains(idx) {
            select(filtered[idx].id)
        } else if let top = filtered.first {
            select(top.id)
        } else if !trimmedQuery.isEmpty {
            select(trimmedQuery)
        }
    }
}

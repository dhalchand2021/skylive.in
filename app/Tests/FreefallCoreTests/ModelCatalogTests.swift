import Foundation
import Testing
@testable import FreefallCore

@Suite struct ModelCatalogTests {
    @Test func parseOpenRouterJSONExtractsVisionContextPriceAndSortsBatchLast() throws {
        let json = """
        {
          "data": [
            {
              "id": "  ",
              "name": "Blank"
            },
            {
              "id": "openai/gpt-6.3-astra:batch",
              "name": "OpenAI: GPT-6.3 Astra (batch)",
              "created": 2000,
              "context_length": 400000,
              "architecture": { "modality": "text+image->text", "input_modalities": ["text", "image"] },
              "pricing": { "prompt": "0.000001" }
            },
            {
              "id": "deepseek/deepseek-v4.1-flash-1214",
              "name": "DeepSeek: DeepSeek V4.1 Flash 1214",
              "created": 1800,
              "context_length": 1048576,
              "architecture": { "input_modalities": ["text", "image"] },
              "pricing": { "prompt": "0.000000018" }
            },
            {
              "id": "deepseek/deepseek-v4.1-flash-1214",
              "name": "Duplicate entry should be ignored",
              "created": 100
            },
            {
              "id": "meta/muse-free",
              "name": "Meta: Muse Free",
              "created": 1900,
              "context_length": 128000,
              "architecture": { "modality": "text+image->text" },
              "pricing": { "prompt": "0" }
            },
            {
              "id": "qwen/qwen-coder-text",
              "name": "Qwen Coder",
              "created": 1700,
              "architecture": { "modality": "text->text", "input_modalities": ["text"] },
              "pricing": { "prompt": "0.0000025" }
            }
          ]
        }
        """

        let parsed = try ModelCatalog.parseOpenRouterJSON(Data(json.utf8))
        #expect(parsed.map(\.id) == [
            "meta/muse-free",
            "deepseek/deepseek-v4.1-flash-1214",
            "qwen/qwen-coder-text",
            "openai/gpt-6.3-astra:batch",
        ])

        let muse = parsed[0]
        #expect(muse.supportsVision)
        #expect(muse.subtitle == "128k ctx · Free")

        let deepseek = parsed[1]
        #expect(deepseek.supportsVision)
        #expect(deepseek.contextLength == 1_048_576)
        #expect(abs((deepseek.promptPerMillion ?? 0) - 0.018) < 0.0001)
        #expect(deepseek.subtitle == "1M ctx · $0.02/M")

        let coder = parsed[2]
        #expect(!coder.supportsVision)
        #expect(coder.subtitle == "$2.50/M")

        #expect(parsed[3].isBatchVariant)
    }

    @Test func filterHonorsVisionOnlyBatchSuppressionMultiTermAndPrefixRanking() {
        let models = [
            ModelOption(id: "vendor/other-flash", name: "Vendor: Other Flash", supportsVision: true),
            ModelOption(id: "google/gemini-3.1-flash-lite", name: "Google: Gemini 3.1 Flash Lite", supportsVision: true),
            ModelOption(id: "google/gemini-3.1", name: "Google: Gemini 3.1", supportsVision: true),
            ModelOption(id: "google/gemini-3.1-flash:batch", name: "Google: Gemini 3.1 Flash (batch)", supportsVision: true),
            ModelOption(id: "text/pure-llm", name: "Pure Text", supportsVision: false),
        ]

        // Vision filter hides text-only and :batch by default
        let visionDefault = ModelCatalog.filter(models, query: "", visionOnly: true)
        #expect(!visionDefault.contains { $0.id == "text/pure-llm" })
        #expect(!visionDefault.contains { $0.isBatchVariant })

        // All filter includes text-only, still hides :batch unless asked
        let allDefault = ModelCatalog.filter(models, query: "", visionOnly: false)
        #expect(allDefault.contains { $0.id == "text/pure-llm" })
        #expect(!allDefault.contains { $0.isBatchVariant })

        // Query mentioning batch includes batch variants
        let withBatch = ModelCatalog.filter(models, query: "batch", visionOnly: true)
        #expect(withBatch.map(\.id) == ["google/gemini-3.1-flash:batch"])

        // Multi-term case-insensitive search matches across id + name
        let multi = ModelCatalog.filter(models, query: "google lite", visionOnly: true)
        #expect(multi.map(\.id) == ["google/gemini-3.1-flash-lite"])

        // Exact ID / prefix matches rank ahead of substring matches
        let ranked = ModelCatalog.filter(models, query: "google/gemini-3.1", visionOnly: true)
        #expect(ranked.first?.id == "google/gemini-3.1")
    }

    @Test func curatedPresetsCoverEveryProviderWithDefaultPresent() {
        for p in BrainLaunch.providers {
            let presets = ModelCatalog.curatedPresets(for: p.name)
            #expect(!presets.isEmpty)
            #expect(presets.contains { $0.id == p.defaultModel })
        }
        let unknown = ModelCatalog.curatedPresets(for: "UnknownProvider")
        #expect(unknown.first?.id == BrainLaunch.provider(named: "UnknownProvider").defaultModel)
    }

    @Test func expandedGeminiAndAntigravityPresetsPresent() {
        let gemini = ModelCatalog.curatedPresets(for: "Gemini").map(\.id)
        #expect(gemini.first == "gemini-helium")
        #expect(gemini.contains("gemini-4-hydrogen"))
        #expect(gemini.contains("gemini-4-neon"))
        #expect(gemini.contains("gemini-4-carbon"))
        #expect(gemini.contains("gemini-4-argon"))
        #expect(gemini.contains("gemini-3.8-flash"))

        let cu = ModelCatalog.curatedPresets(for: "Gemini Computer Use").map(\.id)
        #expect(cu == ["gemini-4-neon", "gemini-4-hydrogen"])

        let agy = ModelCatalog.curatedPresets(for: "Antigravity").map(\.id)
        #expect(agy == [
            "gemini-helium-low",
            "gemini-helium-medium",
            "gemini-helium-high",
            "gemini-helium-xhigh",
            "gemini-4-neon-medium",
            "gemini-4-neon-high",
            "gemini-4-carbon-medium",
            "gemini-4-hydrogen-low",
        ])
        #expect(!agy.contains("gemini-helium"))
        #expect(!agy.contains("gemini-4-argon-medium"))
        #expect(!agy.contains("gemini-3.8-flash-medium"))
        #expect(!agy.contains("gemini-4-hydrogen-medium"))

        let or = ModelCatalog.curatedPresets(for: "OpenRouter").map(\.id)
        #expect(or.first == "google/gemini-helium")
        #expect(or.contains("google/gemini-4-hydrogen"))
        #expect(or.contains("google/gemini-3.8-flash"))
    }
}

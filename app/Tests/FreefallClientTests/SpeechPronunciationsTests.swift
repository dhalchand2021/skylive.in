import Testing
@testable import FreefallClient

struct SpeechPronunciationsTests {
    @Test func preservesAccentsAndOnlyReplacesWholeWords() {
        let rules = "Hako = Ráco\nAPI = a pê i"
        #expect(SpeechPronunciations.apply(rules, to: "Hako, HAKO! Hakone usa API e ação.") ==
            "Ráco, Ráco! Hakone usa a pê i e ação.")
        #expect(SpeechPronunciations.apply("", to: "ac\u{327}a\u{303}o") == "ação")
    }

    @Test func replacementsAreLiteralAndDoNotCascade() {
        #expect(SpeechPronunciations.apply("A+B = $1\n$1 = outro", to: "A+B e $1") == "$1 e outro")
        #expect(SpeechPronunciations.apply("Hako = Ráco\nRáco = outro", to: "Hako") == "Ráco")
        #expect(SpeechPronunciations.apply("inválido\n = \n", to: "Olá") == "Olá")
    }
}

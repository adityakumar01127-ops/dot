package dev.dot.android

enum class SafetyTier { T0_AUTO, T1_REVERSIBLE, T2_CONFIRM }

object DotSafetyGate {
    private val tier2Pattern = Regex(
        "\\b(delete|remove|trash|uninstall|send|post|publish|pay|payment|transfer|checkout|purchase|buy|password)\\b",
        RegexOption.IGNORE_CASE,
    )

    fun classify(kind: String, targetLabel: String = "", isPasswordField: Boolean = false): SafetyTier {
        if (isPasswordField) return SafetyTier.T2_CONFIRM
        if (tier2Pattern.containsMatchIn(targetLabel)) return SafetyTier.T2_CONFIRM
        return when (kind) {
            "scroll", "back", "home", "tree.inspect" -> SafetyTier.T0_AUTO
            "app.open", "url.open", "media.play", "click", "type.text" -> SafetyTier.T1_REVERSIBLE
            else -> SafetyTier.T2_CONFIRM
        }
    }
}

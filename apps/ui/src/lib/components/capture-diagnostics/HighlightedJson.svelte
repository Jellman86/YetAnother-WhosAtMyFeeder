<script lang="ts">
    import { diagnosticJson, tokenizeJson, type JsonTokenKind } from '../../utils/capture-diagnostics-format';

    /**
     * JSON as readable text. Each part is set apart by ink, weight and slant together, from the word
     * tokens that keep their contrast in every theme. Status colours are left out on purpose: a green
     * string would read as a state. Every part is rendered as text, never as markup.
     */
    let { value }: { value: unknown } = $props();

    const INK: Readonly<Record<JsonTokenKind, string>> = {
        key: 'font-semibold text-accent-ink',
        string: 'text-ink',
        number: 'font-semibold text-strong',
        boolean: 'font-semibold text-strong italic',
        null: 'text-muted italic',
        punctuation: 'text-muted',
        space: ''
    };

    const tokens = $derived(tokenizeJson(diagnosticJson(value)));
</script>

<pre class="whitespace-pre-wrap wrap-anywhere font-mono text-xs leading-relaxed text-ink" data-highlighted-json><code>{#each tokens as token}<span class={INK[token.kind]}>{token.text}</span>{/each}</code></pre>

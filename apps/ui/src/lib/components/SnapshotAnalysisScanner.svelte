<script lang="ts">
    /** The photograph being read, with a light passing over it while the model works. */
    let { imageUrl = null, scanning }: { imageUrl?: string | null; scanning: boolean } = $props();
</script>

<div class="snapshot-analysis-scanner media-frame relative h-full w-full overflow-hidden rounded-xl bg-media">
    {#if imageUrl}
        <img src={imageUrl} alt="" class="absolute inset-0 h-full w-full object-cover" />
    {/if}
    {#if scanning}
        <div class="snapshot-analysis-sweep motion-reduce:animate-none absolute inset-x-0 -top-1/3 h-1/3 border-b-2 border-on-media-accent bg-on-media-accent/25"></div>
    {/if}
</div>

<style>
    .snapshot-analysis-sweep {
        animation: snapshot-scan 1.45s ease-in-out infinite;
    }

    @keyframes snapshot-scan {
        0% {
            transform: translateY(-80%);
        }
        50% {
            transform: translateY(260%);
        }
        100% {
            transform: translateY(-80%);
        }
    }
</style>

import { mount } from 'svelte';
import { i18nReady } from '../src/lib/i18n';
import '../src/app.css';
import AnalysisOverlayFixture from './AnalysisOverlayFixture.svelte';
await i18nReady;
const target = document.getElementById('app');
if (!target) throw new Error('Missing analysis overlay fixture mount');
mount(AnalysisOverlayFixture, { target });

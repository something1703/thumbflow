// Test helper: the synthetic FIXTURE run (src/fixtures/site/runs/fixture-e2-burst), parsed through the real parsers.
import csv from '../fixtures/site/runs/fixture-e2-burst/images.csv?raw';
import rawTimeline from '../fixtures/site/runs/fixture-e2-burst/timeline.json';
import rawSummary from '../fixtures/site/runs/fixture-e2-burst/summary.json';
import rawConfig from '../fixtures/site/config.json';
import rawBuild from '../fixtures/site/build.json';
import { parseImagesCsv } from './csv';
import { parseBuild, parseConfig, parseSummary, parseTimeline } from './contracts';

export const fixtureTimeline = parseTimeline(rawTimeline);
export const fixtureImages = parseImagesCsv(csv, Date.parse(fixtureTimeline.started_at));
export const fixtureSummary = parseSummary(rawSummary);
export const fixtureConfig = parseConfig(rawConfig);
export const fixtureBuild = parseBuild(rawBuild);
export const fixtureCsv = csv;
export { rawTimeline };

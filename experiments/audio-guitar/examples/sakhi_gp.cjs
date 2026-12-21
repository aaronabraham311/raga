// Import the performance as alphaTex and verify the exported Guitar Pro file.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const at = require('../artifacts/audio/notation/node_modules/@coderline/alphatab');
const slug = process.argv[2] || 'sakhi';
const chart = JSON.parse(fs.readFileSync(`artifacts/${slug}-chart.json`, 'utf8'));
const lead = process.argv[4] === 'lead';
const output = lead ? slug + '-lead' : slug;
const importer = new at.importer.AlphaTexImporter();
const settings = new at.Settings();
importer.initFromString(fs.readFileSync(`artifacts/${output}.atex`, 'utf8'), settings);
const score = importer.readScore();
function contents(score) {
    const staff = score.tracks[0].staves[0];
    assert.equal(staff.capo, chart.capo);
    assert.equal(score.tempo, lead ? chart.quarter_bpm * 1.5 : chart.quarter_bpm);
    assert.equal(staff.bars.length, Number(process.argv[3] || 100));
    return staff.bars.map(bar => {
        const beats = bar.voices[0].beats;
        assert.equal(beats.reduce((sum,b) => sum+b.playbackDuration, 0), lead ? 12*480 : chart.grouping.reduce((a,b)=>a+b)*480);
        return beats.map(b => [b.playbackDuration, b.notes.map(n => [n.string,n.fret,n.realValue]).sort()]);
    });
}
const expected = contents(score);
const gp = new at.exporter.Gp7Exporter().export(score, settings);
assert.deepEqual(contents(at.importer.ScoreLoader.loadScoreFromBytes(gp, settings)), expected);
fs.writeFileSync(`artifacts/${output}.gp`, gp);
console.log('Guitar Pro round trip passed for',expected.flat().length,'beats');

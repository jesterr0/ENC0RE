// Vite plugin: writes third-party-licenses.txt into the client build with the
// license text of every npm package whose code ends up in the bundle. Bundling
// strips the packages' own license files, and their licenses (MIT, ISC…) ask
// for the notice to travel with copies of the code.
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import type { Plugin } from 'vite';

// Packages that reach the build only as generated CSS (no module in a chunk).
const CSS_ONLY = ['tailwindcss', 'tw-animate-css'];

type Pkg = { name: string; version: string; license: string; dir: string };

function packageOf(file: string): Pkg | null {
	let dir = dirname(file.split('?')[0]);
	while (dir.includes('node_modules')) {
		const manifest = join(dir, 'package.json');
		if (existsSync(manifest)) {
			const json = JSON.parse(readFileSync(manifest, 'utf8'));
			// Nested package.json files ({"type": "module"}) have no name.
			if (json.name && json.version) {
				return { name: json.name, version: json.version, license: json.license ?? '', dir };
			}
		}
		dir = dirname(dir);
	}
	return null;
}

function licenseText(dir: string): string {
	const file = readdirSync(dir).find((f) => /^(licen[cs]e|copying)(\.|$)/i.test(f));
	return file ? readFileSync(join(dir, file), 'utf8').trim() : '(no license file in the package)';
}

export function thirdPartyLicenses(): Plugin {
	return {
		name: 'enc0re-third-party-licenses',
		apply: 'build',
		generateBundle(_options, bundle) {
			if (this.environment?.config.consumer !== 'client') return;
			const found = new Map<string, Pkg>();
			for (const item of Object.values(bundle)) {
				if (item.type !== 'chunk') continue;
				for (const id of Object.keys(item.modules)) {
					if (!id.includes('node_modules')) continue;
					const pkg = packageOf(id);
					if (pkg) found.set(pkg.name, pkg);
				}
			}
			for (const name of CSS_ONLY) {
				const pkg = packageOf(join(process.cwd(), 'node_modules', name, 'package.json'));
				if (pkg) found.set(pkg.name, pkg);
			}
			const sorted = [...found.values()].sort((a, b) => a.name.localeCompare(b.name));
			const header =
				'Third-party software in the Enc0re web interface\n\n' +
				'The packages below are bundled into this build. Each section is the\n' +
				"package's own license file.\n";
			const rule = '='.repeat(72);
			const sections = sorted.map((p) => {
				const text = licenseText(p.dir);
				// No "license" in package.json (svelte-toolbelt): name it from the file.
				const license = p.license || `${text.split('\n')[0].trim()}, from its license file`;
				return `${rule}\n${p.name} ${p.version} (${license})\n${rule}\n\n${text}\n`;
			});
			this.emitFile({
				type: 'asset',
				fileName: 'third-party-licenses.txt',
				source: [header, ...sections].join('\n')
			});
		}
	};
}

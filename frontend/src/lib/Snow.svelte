<script lang="ts">
	// Seasonal snow (Settings → Appearance, "Seasonal effects"). A canvas over the
	// page that never takes clicks. It stays off when the visitor asks the system
	// for reduced motion, and pauses with the tab (requestAnimationFrame does).
	import { onMount } from 'svelte';

	let canvas: HTMLCanvasElement;

	type Flake = { x: number; y: number; r: number; speed: number; drift: number; phase: number };

	onMount(() => {
		const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
		const ctx = canvas.getContext('2d');
		if (!ctx) return;
		let flakes: Flake[] = [];
		let frame = 0;
		let last = 0;
		let width = 0;
		let height = 0;
		// The colour follows the scheme; read it about once a second, not every frame.
		let color = '';
		let colorAt = -Infinity;

		const flake = (y = Math.random() * height): Flake => ({
			x: Math.random() * width,
			y,
			r: 1 + Math.random() * 2.2,
			speed: 18 + Math.random() * 32,
			drift: 8 + Math.random() * 16,
			phase: Math.random() * Math.PI * 2
		});

		function resize() {
			const ratio = window.devicePixelRatio || 1;
			width = window.innerWidth;
			height = window.innerHeight;
			canvas.width = Math.round(width * ratio);
			canvas.height = Math.round(height * ratio);
			ctx!.setTransform(ratio, 0, 0, ratio, 0, 0);
			// About one flake per 12,000 px², capped so a large screen stays light.
			const count = Math.min(140, Math.round((width * height) / 12_000));
			flakes = Array.from({ length: count }, (_, i) => flakes[i] ?? flake());
		}

		function draw(now: number) {
			const dt = last ? Math.min((now - last) / 1000, 0.1) : 0;
			last = now;
			ctx!.clearRect(0, 0, width, height);
			if (now - colorAt > 1000) {
				color = getComputedStyle(canvas).color;
				colorAt = now;
			}
			ctx!.fillStyle = color;
			for (const f of flakes) {
				f.y += f.speed * dt;
				f.phase += dt;
				const x = f.x + Math.sin(f.phase) * f.drift;
				if (f.y - f.r > height) Object.assign(f, flake(-f.r));
				ctx!.globalAlpha = 0.35 + f.r / 6;
				ctx!.beginPath();
				ctx!.arc(x, f.y, f.r, 0, Math.PI * 2);
				ctx!.fill();
			}
			frame = requestAnimationFrame(draw);
		}

		function start() {
			cancelAnimationFrame(frame);
			ctx!.clearRect(0, 0, width, height);
			if (motion.matches) return;
			last = 0;
			frame = requestAnimationFrame(draw);
		}

		resize();
		start();
		window.addEventListener('resize', resize);
		motion.addEventListener('change', start);
		return () => {
			cancelAnimationFrame(frame);
			window.removeEventListener('resize', resize);
			motion.removeEventListener('change', start);
		};
	});
</script>

<canvas bind:this={canvas} class="snow" aria-hidden="true"></canvas>

<style>
	@layer components {
		.snow {
			position: fixed;
			inset: 0;
			width: 100vw;
			height: 100vh;
			pointer-events: none;
			z-index: 40;
			/* The flakes' colour: white on dark, a cool grey on light (where white vanishes). */
			color: var(--snow-color, #fff);
		}

		:global([data-scheme='light']) .snow {
			color: var(--snow-color, #9fb3c8);
		}

		@media (prefers-reduced-motion: reduce) {
			.snow {
				display: none;
			}
		}
	}
</style>

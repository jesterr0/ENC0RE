// Save/error messages shown beside the control that caused them, not at the top
// of a long section. Mark areas with data-feedback="name" and put a
// <FeedbackLine {feedback} at="name" /> inside each; anything outside a marked
// area reports at "top".
//
//   const feedback = new Feedback();
//   <section {@attach feedback.track}> … <div data-feedback="css"> … <FeedbackLine {feedback} at="css" /></div>
//   feedback.run(() => api.save(…), 'Saved.');
//
// The area is taken from the last pointer press or focus inside the tracked
// element, so a select's menu (rendered elsewhere in the page) still counts as
// the area of its button.
export class Feedback {
	at = $state('top');
	ok = $state<string | null>(null);
	error = $state<string | null>(null);
	#zone = 'top';

	track = (node: HTMLElement) => {
		const note = (event: Event) => {
			const zone = (event.target as Element | null)?.closest('[data-feedback]') ?? null;
			this.#zone = (node.contains(zone) && zone?.getAttribute('data-feedback')) || 'top';
		};
		node.addEventListener('pointerdown', note, true);
		node.addEventListener('focusin', note, true);
		return () => {
			node.removeEventListener('pointerdown', note, true);
			node.removeEventListener('focusin', note, true);
		};
	};

	/** Runs fn; shows message (if any) on success, the error on failure. Returns success. */
	async run(fn: () => Promise<unknown>, message?: string | null, at?: string): Promise<boolean> {
		this.at = at ?? this.#zone;
		this.ok = null;
		this.error = null;
		try {
			await fn();
			if (message) this.ok = message;
			return true;
		} catch (e) {
			this.error = (e as Error).message;
			return false;
		}
	}

	/** Show a message without running anything. */
	show(kind: 'ok' | 'error', text: string, at?: string) {
		this.at = at ?? this.#zone;
		this.ok = kind === 'ok' ? text : null;
		this.error = kind === 'error' ? text : null;
	}

	clear() {
		this.ok = null;
		this.error = null;
	}
}

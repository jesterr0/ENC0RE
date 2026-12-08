import { isStaff } from '#lib/permissions.ts';
// Whether a header link a manager can hide (Settings → Navigation) is still on for
// this member. The home page drops the sections that lead to a hidden page; managers
// always see everything.
import type { NavItem } from '#lib/api.ts';
import { session } from '#lib/session.svelte.ts';

export function navShown(key: NavItem): boolean {
	const info = session.info;
	if (!info?.user) return false;
	return isStaff(info.user.role) || !info.nav_hidden.includes(key);
}

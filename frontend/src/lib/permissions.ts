import type { LabelFields, Role } from './api.ts';

export function isAdmin(role: Role | undefined): boolean {
	return role === 'admin';
}

export function isStaff(role: Role | undefined): boolean {
	return isAdmin(role) || role === 'manager';
}

export function isPolicyLabel(label: LabelFields): boolean {
	return label.forum_moderator || label.exempt || label.min_points !== null;
}

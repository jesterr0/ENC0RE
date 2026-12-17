<script lang="ts">
	import { timestampDate } from '#lib/format.ts';
	import { SvelteMap, SvelteSet } from 'svelte/reactivity';
	import Hint from '#lib/components/Hint.svelte';
	import {
		api,
		type ApiToken,
		type Invite,
		type InviteRole,
		type IssuedLink,
		type Member,
		type MemberLabel,
		type Role
	} from '#lib/api.ts';
	import Avatar from '#lib/Avatar.svelte';
	import LabelChip from '#lib/LabelChip.svelte';
	import { reloadLabels } from '#lib/labels.svelte.ts';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.ts';
	import Tags from '@lucide/svelte/icons/tags';
	import IssuedLinkNotice from '#lib/IssuedLinkNotice.svelte';
	import Modal from '#lib/components/Modal.svelte';
	import { isAdmin, isPolicyLabel, isStaff } from '#lib/permissions.ts';
	import { loadSession, session } from '#lib/session.svelte.ts';
	import Select from '#lib/components/Select.svelte';

	const INVITE_ROLES: { value: InviteRole; label: string }[] = [
		{ value: 'manager', label: 'Manager' },
		{ value: 'member', label: 'Member' }
	];

	const ROLES: { value: Role; label: string }[] = [
		{ value: 'admin', label: 'Admin' },
		...INVITE_ROLES
	];
	const admin = $derived(isAdmin(session.info?.user?.role));
	const staff = $derived(isStaff(session.info?.user?.role));

	let members = $state<Member[]>([]);
	// Every label, hidden ones included (managers), in display order.
	let labels = $state<MemberLabel[]>([]);
	let maxPerMember = $state(8);
	const labelById = $derived(new Map(labels.map((l) => [l.id, l])));
	let invites = $state<Invite[]>([]);
	let error = $state<string | null>(null);
	let issued = $state<{ link: IssuedLink; label: string } | null>(null);
	const passwordResets = new SvelteMap<number, IssuedLink>();
	const resettingPasswords = new SvelteSet<number>();
	let showClosedInvites = $state(false);
	// A member's personal API tokens (names and dates only), in a dialog.
	let tokensOf = $state<Member | null>(null);
	let tokens = $state<ApiToken[]>([]);
	let tokensOpen = $state(false);
	let tokensError = $state<string | null>(null);

	let editing = $state<Member | null>(null);
	let editOpen = $state(false);
	let editError = $state<string | null>(null);
	let savingMember = $state(false);

	function editMember(member: Member) {
		editError = null;
		editing = member;
		editOpen = true;
	}

	async function saveMember(event: SubmitEvent) {
		event.preventDefault();
		const member = editing;
		if (!member || savingMember) return;
		const form = new FormData(event.currentTarget as HTMLFormElement);
		const username = String(form.get('username')).trim();
		const email = String(form.get('email')).trim() || null;
		const patch: Parameters<typeof api.updateMember>[1] = {};
		if (username !== member.username) {
			if (!/^[A-Za-z0-9_.-]{2,64}$/.test(username)) {
				editError = 'Use 2–64 letters, numbers, periods, underscores, or hyphens.';
				return;
			}
			patch.username = username;
		}
		if (email !== (member.email ?? null)) patch.email = email;
		editError = null;
		savingMember = true;
		try {
			if (Object.keys(patch).length) await api.updateMember(member.id, patch);
			editOpen = false;
			if (patch.username && member.id === session.info?.user?.id) await loadSession();
			await reload();
		} catch (e) {
			editError = (e as Error).message;
		} finally {
			savingMember = false;
		}
	}

	let search = $state('');
	let roleFilter = $state<'' | Role>('');
	let hideDeactivated = $state(false);
	let labelFilter = $state('');
	let twoFactorFilter = $state<'' | 'missing'>('');
	let staleFilter = $state('');
	let sort = $state<'name' | 'seen' | 'signin' | 'claims' | 'newest'>('name');

	// The page loads every member, so searching, filtering and ordering happen here.
	const shownMembers = $derived.by(() => {
		const needle = search.trim().toLowerCase();
		const time = (v: string | null) => (v ? Date.parse(v) : 0);
		const seen = (m: Member) => Math.max(time(m.last_seen_at), time(m.last_login_at));
		const seenWithin = (m: Member, days: number) => seen(m) > Date.now() - days * 86_400_000;
		const rows = members.filter(
			(m) =>
				(!hideDeactivated || m.is_active) &&
				(!roleFilter || m.role === roleFilter) &&
				(!labelFilter || m.labels.some((a) => String(a.label_id) === labelFilter)) &&
				(!twoFactorFilter || (m.two_factor_required && !m.two_factor_enabled)) &&
				(!staleFilter || !seenWithin(m, Number(staleFilter))) &&
				(!needle ||
					m.username.toLowerCase().includes(needle) ||
					(m.email ?? '').toLowerCase().includes(needle))
		);
		const by = {
			name: (a: Member, b: Member) => a.username.localeCompare(b.username),
			seen: (a: Member, b: Member) => seen(b) - seen(a),
			signin: (a: Member, b: Member) => time(b.last_login_at) - time(a.last_login_at),
			claims: (a: Member, b: Member) =>
				b.active_claims - a.active_claims || a.username.localeCompare(b.username),
			newest: (a: Member, b: Member) => time(b.created_at) - time(a.created_at)
		}[sort];
		return rows.toSorted(by);
	});
	const filtering = $derived(
		search.trim() !== '' ||
			roleFilter !== '' ||
			labelFilter !== '' ||
			twoFactorFilter !== '' ||
			staleFilter !== '' ||
			hideDeactivated
	);
	const deactivatedCount = $derived(members.filter((m) => !m.is_active).length);
	// Admins: members who asked for a reset link at sign-in, longest waiting first.
	const resetRequests = $derived(
		members
			.filter((m) => m.is_active && m.reset_requested_at)
			.toSorted((a, b) => Date.parse(a.reset_requested_at!) - Date.parse(b.reset_requested_at!))
	);

	const visibleInvites = $derived(
		showClosedInvites ? invites : invites.filter((i) => i.status === 'pending')
	);

	async function reload() {
		try {
			let info;
			[members, invites, info] = await Promise.all([api.members(), api.invites(), api.labels()]);
			labels = info.labels;
			maxPerMember = info.max_per_member;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		if (staff) reload();
	});

	async function act(fn: () => Promise<unknown>) {
		error = null;
		try {
			await fn();
		} catch (e) {
			error = (e as Error).message;
		}
		// Also after a refusal, so controls show what the server kept.
		if (staff) await reload();
	}

	function createInvite(event: SubmitEvent) {
		event.preventDefault();
		const formEl = event.currentTarget as HTMLFormElement;
		const form = new FormData(formEl);
		act(async () => {
			const link = await api.createInvite(
				(form.get('role') ?? 'member') as InviteRole,
				Number(form.get('days')),
				String(form.get('note') ?? '')
			);
			issued = { link, label: 'Invite link' };
			formEl.reset();
		});
	}

	async function resetPassword(member: Member) {
		resettingPasswords.add(member.id);
		error = null;
		try {
			const link = await api.issuePasswordReset(member.id);
			passwordResets.set(member.id, link);
			// Issuing answers a reset request: the nav count drops.
			if (member.reset_requested_at) void loadSession();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			resettingPasswords.delete(member.id);
		}
	}

	function dismissResetRequest(member: Member) {
		act(async () => {
			await api.dismissResetRequest(member.id);
			await loadSession();
		});
	}

	// The request row shows the issued link until it's dismissed; then the request goes.
	function closeRequest(member: Member) {
		passwordResets.delete(member.id);
		member.reset_requested_at = null;
	}

	// Two-factor reset asks once more inline (ThemeSettings' delete does the same).
	let confirmingReset = $state<number | null>(null);

	function resetTwoFactor(member: Member) {
		confirmingReset = null;
		act(() => api.resetMemberTwoFactor(member.id));
	}

	function setRole(member: Member, role: Role) {
		updateAccess(member, { role });
	}

	function setActive(member: Member, is_active: boolean) {
		updateAccess(member, { is_active });
	}

	function updateAccess(member: Member, patch: Parameters<typeof api.updateMember>[1]) {
		act(async () => {
			await api.updateMember(member.id, patch);
			if (member.id === session.info?.user?.id) await loadSession();
		});
	}

	function toggleLabel(member: Member, labelId: number, on: boolean) {
		const ids = member.labels.map((a) => a.label_id).filter((id) => id !== labelId);
		if (on) ids.push(labelId);
		act(async () => {
			await api.setMemberLabels(member.id, ids);
			await reloadLabels();
		});
	}

	function removeAvatar(member: Member) {
		act(() => api.removeMemberAvatar(member.id));
	}

	async function showTokens(member: Member) {
		tokensOf = member;
		tokensError = null;
		tokens = [];
		tokensOpen = true;
		try {
			tokens = await api.memberApiTokens(member.id);
		} catch (e) {
			tokensError = (e as Error).message;
		}
	}

	async function revokeToken(token: ApiToken) {
		if (!tokensOf) return;
		tokensError = null;
		try {
			await api.revokeMemberApiToken(tokensOf.id, token.id);
		} catch (e) {
			tokensError = (e as Error).message;
		}
		try {
			tokens = await api.memberApiTokens(tokensOf.id);
		} catch {
			// The error above, if any, is already shown.
		}
		await reload();
	}

	function when(value: string | null) {
		return value ? timestampDate(value) : '—';
	}
</script>

<main>
	<h1>Members</h1>

	{#if !staff}
		<p class="error">Staff only.</p>
	{:else}
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		{#if issued}
			{#key issued.link.path}
				<IssuedLinkNotice link={issued.link} label={issued.label} ondismiss={() => (issued = null)} />
			{/key}
		{/if}

		{#if admin && resetRequests.length}
			<section aria-labelledby="reset-requests-heading" class="card">
				<h2 id="reset-requests-heading">Password reset requests</h2>
				<p class="muted requests-intro">Asked for at sign-in. Anyone can ask for any username, so send the link only
					through a channel you know is the member's own, and dismiss requests they didn't make.</p>
				<ul class="requests">
					{#each resetRequests as m (m.id)}
						{@const resetLink = passwordResets.get(m.id)}
						<li>
							<span class="who">
								<Avatar url={m.avatar_url} name={m.username} size={28} />
								<strong>{m.username}</strong>
							</span>
							<span class="muted">asked {when(m.reset_requested_at!)}</span>
							{#if !resetLink}
								<span class="actions">
									<button class="small" disabled={resettingPasswords.has(m.id)}
										onclick={() => resetPassword(m)}
										aria-label={`Issue a password reset link for ${m.username}`}>Issue reset link</button>
									<button class="secondary small" onclick={() => dismissResetRequest(m)}
										aria-label={`Dismiss ${m.username}'s reset request`}>Dismiss</button>
								</span>
							{:else}
								<div class="request-link">
									{#key resetLink.path}
										<IssuedLinkNotice link={resetLink} label={`Password reset link for ${m.username}`}
											ondismiss={() => closeRequest(m)} />
									{/key}
								</div>
							{/if}
						</li>
					{/each}
				</ul>
			</section>
		{/if}

		<section aria-labelledby="invite-heading" class="card">
			<h2 id="invite-heading">Invite someone</h2>
			<form class="row" onsubmit={createInvite}>
				{#if admin}
					<div class="field">
						<label for="invite-role">Role</label>
						<Select id="invite-role" name="role" value="member" options={INVITE_ROLES} />
					</div>
				{/if}
				<div class="field">
					<label for="invite-days">Expires after (days)</label>
					<input id="invite-days" name="days" type="number" inputmode="numeric" min="1" max="30"
						value="7" required />
				</div>
				<div class="field grow">
					<label for="invite-note">Note (who it's for)</label>
					<input id="invite-note" name="note" maxlength="200" autocomplete="off" />
				</div>
				<button type="submit">Create invite link</button>
			</form>

			<div class="invites-head">
				<h3>Invites</h3>
				<label class="inline">
					<input type="checkbox" bind:checked={showClosedInvites} /> Show used, revoked, and expired
				</label>
			</div>
			{#if visibleInvites.length === 0}
				<p class="muted">No {showClosedInvites ? '' : 'pending '}invites.</p>
			{:else}
				<ul class="invites">
					{#each visibleInvites as invite (invite.id)}
						<li>
							<span class="badge">{invite.role}</span>
							<span>{invite.note ?? 'No note'}</span>
							<span class="muted">
								{#if invite.status === 'pending'}
									expires {when(invite.expires_at)}
								{:else if invite.status === 'used'}
									used by {invite.used_by}
								{:else}
									{invite.status}
								{/if}
							</span>
							{#if invite.status === 'pending'}
								<button class="secondary small" onclick={() => act(() => api.revokeInvite(invite.id))}>
									Revoke
								</button>
							{/if}
						</li>
					{/each}
				</ul>
			{/if}
		</section>

		<section aria-labelledby="members-heading">
			<h2 id="members-heading">Members</h2>
			<div class="filters">
				<input type="search" bind:value={search} aria-label="Search members" maxlength="100"
					placeholder={admin ? 'Search username or email' : 'Search username'} autocomplete="off" />
				<Select id="member-role-filter" aria-label="Role" bind:value={roleFilter} options={[
					{ value: '', label: 'All roles' },
					...ROLES
				]} />
				{#if labels.length}
					<Select id="member-label-filter" aria-label="Label" bind:value={labelFilter} options={[
						{ value: '', label: 'Any label' },
						...labels.map((l) => ({ value: String(l.id), label: l.name }))
					]} />
				{/if}
				<Select id="member-seen-filter" aria-label="Last seen" bind:value={staleFilter} options={[
					{ value: '', label: 'Any activity' },
					{ value: '30', label: 'Not seen in 30 days' },
					{ value: '90', label: 'Not seen in 90 days' },
					{ value: '180', label: 'Not seen in 180 days' }
				]} />
				<Select id="member-2fa-filter" aria-label="Two-factor" bind:value={twoFactorFilter} options={[
					{ value: '', label: 'Any two-factor' },
					{ value: 'missing', label: 'Required but off' }
				]} />
				<Select id="member-sort" aria-label="Order by" bind:value={sort} options={[
					{ value: 'name', label: 'Username A–Z' },
					{ value: 'seen', label: 'Recently seen' },
					{ value: 'signin', label: 'Recent sign-in' },
					{ value: 'claims', label: 'Most active claims' },
					{ value: 'newest', label: 'Newest members' }
				]} />
				<label class="inline">
					<input type="checkbox" bind:checked={hideDeactivated} />
					Hide deactivated{deactivatedCount ? ` (${deactivatedCount})` : ''}
				</label>
			</div>
			{#if filtering}
				<p class="muted small" aria-live="polite">{shownMembers.length} of {members.length} shown</p>
			{/if}
			<!-- Focusable so keyboard users can scroll a wide table (responsive-table guide). -->
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="members-heading">
				<table>
					<thead>
						<tr>
							<th scope="col">Username</th>
							<th scope="col">Role</th>
							<th scope="col">Labels</th>
							<th scope="col">Active claims</th>
							<th scope="col"><Hint text="Last used the site or an API token">Last seen</Hint></th>
							<th scope="col">Last sign-in</th>
							{#if admin}<th scope="col">API tokens</th>{/if}
							<th scope="col"><Hint text="Two-factor login"><abbr>2FA</abbr></Hint></th>
							<th scope="col">Status</th>
							<th scope="col"><span class="visually-hidden">Actions</span></th>
						</tr>
					</thead>
					<tbody>
						{#each shownMembers as m (m.id)}
							{@const resetLink = passwordResets.get(m.id)}
							<tr class:inactive={!m.is_active}>
								<th scope="row">
									<span class="who">
										<Avatar url={m.avatar_url} name={m.username} size={28} />
										<span>{m.username}{#if m.id === session.info?.user?.id}{' '}<span class="muted">(you)</span>{/if}</span>
									</span>
								</th>
								<td data-label="Role">
									{#if admin}
										<!-- Re-created on reload, so a refused change shows the kept role. -->
										{#key m}
											<Select aria-label={`Role for ${m.username}`} value={m.role} options={ROLES}
												onchange={(role) => setRole(m, role)} />
										{/key}
									{:else}
										{ROLES.find((role) => role.value === m.role)?.label}
									{/if}
								</td>
								<td data-label="Labels">
									<div class="labels">
										{#each m.labels as a (a.label_id)}
											{@const label = labelById.get(a.label_id)}
											{#if label}
												<Hint text={`Added by ${a.assigned_by ?? 'a former member'} on ${when(a.assigned_at)}`}
													><LabelChip {label} /></Hint>
											{/if}
										{/each}
										{#if labels.some((label) => admin || !isPolicyLabel(label)) && (admin || m.role === 'member')}
											<DropdownMenu.Root>
												<Hint text="Edit labels">{#snippet trigger(props)}<DropdownMenu.Trigger {...props} class="label-edit" aria-label={`Labels for ${m.username}`}
													><Tags class="size-4" aria-hidden="true" /></DropdownMenu.Trigger>{/snippet}</Hint>
												<DropdownMenu.Content align="start" class="member-labels-menu min-w-48">
													<DropdownMenu.Label class="text-(--muted)">Labels for {m.username}</DropdownMenu.Label>
													{#each labels.filter((label) => admin || !isPolicyLabel(label)) as label (label.id)}
														{@const has = m.labels.some((a) => a.label_id === label.id)}
														<DropdownMenu.CheckboxItem checked={has}
															disabled={!has && m.labels.length >= maxPerMember}
															onCheckedChange={(on) => toggleLabel(m, label.id, on)}>
															<LabelChip {label} />
														</DropdownMenu.CheckboxItem>
													{/each}
												</DropdownMenu.Content>
											</DropdownMenu.Root>
										{/if}
									</div>
								</td>
								<td data-label="Active claims">{m.active_claims}</td>
								<td data-label="Last seen">{when(m.last_seen_at ?? m.last_login_at)}</td>
								<td data-label="Last sign-in">{when(m.last_login_at)}</td>
								{#if admin}
									<td data-label="API tokens">
										{#if m.api_tokens > 0}
											<button class="link" onclick={() => showTokens(m)}
												aria-label={`${m.username}'s API tokens (${m.api_tokens})`}>{m.api_tokens}</button>
										{:else}0{/if}
									</td>
								{/if}
								<td data-label="2FA">
									{#if m.two_factor_enabled}On{:else if m.two_factor_required}<span class="error">Required, off</span>{:else}<span class="muted">Off</span>{/if}
								</td>
								<td data-label="Status">{m.is_active ? 'Active' : 'Deactivated'}</td>
								<td class="actions-cell"><div class="actions">
									<a class="small" href={`/activity?target=member:${m.id}`}
										aria-label={`Activity about ${m.username}`}>Activity</a>
									{#if admin}
										<button class="secondary small" disabled={savingMember} onclick={() => editMember(m)}>Edit account</button>
									{/if}
									{#if admin && m.is_active}
										<button class="secondary small" disabled={resettingPasswords.has(m.id)}
											onclick={() => resetPassword(m)}>Reset password</button>
									{/if}
									{#if admin || m.role === 'member'}
										<button class="secondary small" onclick={() => setActive(m, !m.is_active)}>
											{m.is_active ? 'Deactivate' : 'Reactivate'}
										</button>
									{/if}
									{#if admin && m.two_factor_enabled}
										{#if confirmingReset === m.id}
											<button class="small" onclick={() => resetTwoFactor(m)}
												aria-label={`Confirm: reset ${m.username}'s two-factor login and sign them out`}>Reset 2FA and sign out</button>
											<button class="secondary small" onclick={() => (confirmingReset = null)}>Keep</button>
										{:else}
											<button class="secondary small" onclick={() => (confirmingReset = m.id)}
												aria-label={`Reset ${m.username}'s two-factor login`}>Reset 2FA…</button>
										{/if}
									{/if}
									{#if m.avatar_url && (admin || m.role === 'member')}
										<button class="secondary small" onclick={() => removeAvatar(m)}
											aria-label={`Remove ${m.username}'s avatar`}>Remove avatar</button>
									{/if}
								</div></td>
							</tr>
							{#if admin && m.is_active && resetLink && !m.reset_requested_at}
								<tr>
									<td colspan="9">
										{#key resetLink.path}
											<IssuedLinkNotice link={resetLink} label={`Password reset link for ${m.username}`}
												ondismiss={() => passwordResets.delete(m.id)} />
										{/key}
									</td>
								</tr>
							{/if}
						{/each}
					</tbody>
				</table>
				{#if filtering && shownMembers.length === 0}
					<p class="muted">No members match.</p>
				{/if}
			</div>
		</section>
	{/if}
</main>

<Modal bind:open={editOpen} title={`Edit account for ${editing?.username ?? ''}`} dismissable={false}>
	{#if editing}
		<form onsubmit={saveMember} class="grid gap-3">
			<label class="grid gap-1">
				Username
				<input name="username" value={editing.username} required maxlength="64" data-autofocus />
			</label>
			<p class="muted">If you rename this account, tell the member to use the new username the next time they sign in.</p>
			<label class="grid gap-1">
				Contact email (optional)
				<input name="email" type="email" value={editing.email ?? ''} maxlength="254" />
			</label>
			{#if editError}<p class="error" role="alert">{editError}</p>{/if}
			<div class="actions">
				<button type="submit" disabled={savingMember}>Save changes</button>
				<button type="button" class="secondary" disabled={savingMember} onclick={() => (editOpen = false)}>Cancel</button>
			</div>
		</form>
	{/if}
</Modal>

<Modal bind:open={tokensOpen} title={`API tokens of ${tokensOf?.username ?? ''}`}
	onclosed={() => { tokensOf = null; tokens = []; }}>
	<p class="muted">Read-only tokens for the member's own tools. Revoking one stops it on the next request.
		Deactivating the member revokes them all.</p>
	{#if tokensError}<p class="error" role="alert">{tokensError}</p>{/if}
	{#if tokens.length === 0 && !tokensError}
		<p class="muted">No tokens.</p>
	{:else}
		<ul class="tokens">
			{#each tokens as token (token.id)}
				<li>
					<strong>{token.name}</strong>
					<span class="muted">created {when(token.created_at)} · last used {token.last_used_at ? when(token.last_used_at) : 'never'}</span>
					<button class="secondary small" onclick={() => revokeToken(token)}
						aria-label={`Revoke token ${token.name}`}>Revoke</button>
				</li>
			{/each}
		</ul>
	{/if}
</Modal>

<style>
	@layer components {
		.who {
			display: inline-flex;
			align-items: center;
			gap: var(--space-2);
		}
		main {
			display: grid;
			gap: 1.5rem;
		}
		h2 {
			margin-block: 0 0.75rem;
			font-size: var(--text-lg);
		}
		h3 {
			margin: 0;
			font-size: var(--text-base);
		}
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.9rem;
			align-items: end;
		}
		.grow {
			flex: 1;
			min-width: 14rem;
		}
		.filters {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
			align-items: center;
			margin-bottom: 0.75rem;
		}
		.filters input[type='search'] {
			flex: 1 1 14rem;
		}
		.invites-head {
			display: flex;
			justify-content: space-between;
			align-items: center;
			flex-wrap: wrap;
			gap: 0.5rem;
			margin-block: 1.25rem 0.5rem;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
			font-size: var(--text-sm);
		}
		.invites {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			gap: 0.4rem;
		}
		.invites li {
			display: flex;
			gap: 0.75rem;
			align-items: center;
			flex-wrap: wrap;
		}
		.requests {
			list-style: none;
			padding: 0;
			margin: 0.75rem 0 0;
			display: grid;
			gap: 0.6rem;
		}
		.requests li {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem 0.9rem;
			align-items: center;
		}
		.requests .actions {
			margin-inline-start: auto;
		}
		.request-link {
			flex-basis: 100%;
		}
		.requests-intro {
			margin: 0;
			font-size: var(--text-sm);
		}
		.tokens {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			gap: 0.5rem;
		}
		.tokens li {
			display: flex;
			flex-wrap: wrap;
			gap: 0.75rem;
			align-items: center;
		}
		.tokens button {
			margin-inline-start: auto;
		}
		button.link {
			background: none;
			border: 0;
			padding: 0;
			color: var(--accent);
			text-decoration: underline;
			cursor: pointer;
			font: inherit;
		}
		.badge {
			font-size: var(--text-xs);
			padding: 0.05rem 0.5rem;
			border: 1px solid var(--border);
			border-radius: 999px;
		}
		button.small {
			padding: 0.2rem 0.6rem;
			font-size: var(--text-sm);
		}
		.actions {
			display: flex;
			gap: 0.4rem;
			justify-content: end;
			flex-wrap: wrap;
		}
		.labels {
			display: flex;
			flex-wrap: wrap;
			gap: 0.3rem;
			align-items: center;
		}
		.labels :global(.label-edit) {
			display: inline-grid;
			place-items: center;
			padding: 0.2rem;
			border: 1px solid var(--border);
			border-radius: 6px;
			background: none;
			color: var(--muted);
			cursor: pointer;
		}
		.labels :global(.label-edit:hover),
		.labels :global(.label-edit[data-state='open']) {
			color: var(--text);
		}
		tr.inactive th,
		tr.inactive td[data-label] {
			color: var(--muted);
		}
		@container (width < 640px) {
			table,
			thead,
			tbody,
			tr,
			th,
			td {
				display: block;
			}
			thead {
				display: none;
			}
			tr {
				padding-block: 0.4rem;
				border-bottom: 1px solid var(--border);
			}
			th,
			td {
				border: 0;
				padding-block: 0.15rem;
			}
			td[data-label]::before {
				content: attr(data-label) ': ';
				color: var(--muted);
			}
			.actions {
				justify-content: start;
			}
		}
	}
</style>

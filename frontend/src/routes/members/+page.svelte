<script lang="ts">
	import { api, type Invite, type IssuedLink, type Member, type Role } from '#lib/api.ts';
	import Avatar from '#lib/Avatar.svelte';
	import IssuedLinkNotice from '#lib/IssuedLinkNotice.svelte';
	import { session } from '#lib/session.svelte.ts';
	import Select from '#lib/components/Select.svelte';

	const ROLES: { value: Role; label: string }[] = [
		{ value: 'member', label: 'Member' },
		{ value: 'manager', label: 'Manager' }
	];

	let members = $state<Member[]>([]);
	let invites = $state<Invite[]>([]);
	let error = $state<string | null>(null);
	let issued = $state<{ link: IssuedLink; label: string } | null>(null);
	let showClosedInvites = $state(false);

	const visibleInvites = $derived(
		showClosedInvites ? invites : invites.filter((i) => i.status === 'pending')
	);

	async function reload() {
		try {
			[members, invites] = await Promise.all([api.members(), api.invites()]);
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
	});

	async function act(fn: () => Promise<unknown>) {
		error = null;
		try {
			await fn();
		} catch (e) {
			error = (e as Error).message;
		}
		// Also after a refusal, so controls show what the server kept.
		await reload();
	}

	function createInvite(event: SubmitEvent) {
		event.preventDefault();
		const formEl = event.currentTarget as HTMLFormElement;
		const form = new FormData(formEl);
		act(async () => {
			const link = await api.createInvite(
				form.get('role') as Role,
				Number(form.get('days')),
				String(form.get('note') ?? '')
			);
			issued = { link, label: 'Invite link' };
			formEl.reset();
		});
	}

	function resetPassword(member: Member) {
		act(async () => {
			const link = await api.issuePasswordReset(member.id);
			issued = { link, label: `Password reset link for ${member.username}` };
		});
	}

	function setRole(member: Member, role: Role) {
		act(() => api.updateMember(member.id, { role }));
	}

	function setActive(member: Member, is_active: boolean) {
		act(() => api.updateMember(member.id, { is_active }));
	}

	function removeAvatar(member: Member) {
		act(() => api.removeMemberAvatar(member.id));
	}

	function when(value: string | null) {
		return value ? new Date(value).toLocaleDateString() : '—';
	}
</script>

<main>
	<h1>Members</h1>

	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if issued}
		<IssuedLinkNotice link={issued.link} label={issued.label} ondismiss={() => (issued = null)} />
	{/if}

	<section aria-labelledby="invite-heading" class="card">
		<h2 id="invite-heading">Invite someone</h2>
		<form class="row" onsubmit={createInvite}>
			<div class="field">
				<label for="invite-role">Role</label>
				<Select id="invite-role" name="role" value="member" options={ROLES} />
			</div>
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
		<!-- Focusable so keyboard users can scroll a wide table (responsive-table guide). -->
		<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
		<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="members-heading">
			<table>
				<thead>
					<tr>
						<th scope="col">Username</th>
						<th scope="col">Role</th>
						<th scope="col">Active claims</th>
						<th scope="col">Last sign-in</th>
						<th scope="col">Status</th>
						<th scope="col"><span class="visually-hidden">Actions</span></th>
					</tr>
				</thead>
				<tbody>
					{#each members as m (m.id)}
						<tr class:inactive={!m.is_active}>
							<th scope="row">
								<span class="who">
									<Avatar url={m.avatar_url} name={m.username} size={28} />
									<span>{m.username}{#if m.id === session.info?.user?.id}{' '}<span class="muted">(you)</span>{/if}</span>
								</span>
							</th>
							<td data-label="Role">
								<!-- Re-created on reload, so a refused change shows the kept role. -->
								{#key m}
									<Select aria-label={`Role for ${m.username}`} value={m.role} options={ROLES}
										onchange={(role) => setRole(m, role)} />
								{/key}
							</td>
							<td data-label="Active claims">{m.active_claims}</td>
							<td data-label="Last sign-in">{when(m.last_login_at)}</td>
							<td data-label="Status">{m.is_active ? 'Active' : 'Deactivated'}</td>
							<td class="actions-cell"><div class="actions">
								{#if m.is_active}
									<button class="secondary small" onclick={() => resetPassword(m)}>Reset password</button>
									<button class="secondary small" onclick={() => setActive(m, false)}>Deactivate</button>
								{:else}
									<button class="secondary small" onclick={() => setActive(m, true)}>Reactivate</button>
								{/if}
								{#if m.avatar_url}
									<button class="secondary small" onclick={() => removeAvatar(m)}
										aria-label={`Remove ${m.username}'s avatar`}>Remove avatar</button>
								{/if}
							</div></td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	</section>
</main>

<style>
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
</style>

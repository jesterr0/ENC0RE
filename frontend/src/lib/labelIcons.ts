// Icons a member label may use: the core's labels::ICONS (core/src/labels.rs), by Lucide name.
// A core unit test (labels.rs) checks the two lists agree.
import type { Component } from 'svelte';
import Award from '@lucide/svelte/icons/award';
import BadgeCheck from '@lucide/svelte/icons/badge-check';
import Ban from '@lucide/svelte/icons/ban';
import Bookmark from '@lucide/svelte/icons/bookmark';
import Bot from '@lucide/svelte/icons/bot';
import Bug from '@lucide/svelte/icons/bug';
import Camera from '@lucide/svelte/icons/camera';
import Captions from '@lucide/svelte/icons/captions';
import CirclePause from '@lucide/svelte/icons/circle-pause';
import Clapperboard from '@lucide/svelte/icons/clapperboard';
import Clock from '@lucide/svelte/icons/clock';
import Coffee from '@lucide/svelte/icons/coffee';
import Crown from '@lucide/svelte/icons/crown';
import Eye from '@lucide/svelte/icons/eye';
import Film from '@lucide/svelte/icons/film';
import Flag from '@lucide/svelte/icons/flag';
import Flame from '@lucide/svelte/icons/flame';
import Gem from '@lucide/svelte/icons/gem';
import Ghost from '@lucide/svelte/icons/ghost';
import Globe from '@lucide/svelte/icons/globe';
import GraduationCap from '@lucide/svelte/icons/graduation-cap';
import Hammer from '@lucide/svelte/icons/hammer';
import HandHeart from '@lucide/svelte/icons/hand-heart';
import Headphones from '@lucide/svelte/icons/headphones';
import Heart from '@lucide/svelte/icons/heart';
import Hourglass from '@lucide/svelte/icons/hourglass';
import Languages from '@lucide/svelte/icons/languages';
import Leaf from '@lucide/svelte/icons/leaf';
import Medal from '@lucide/svelte/icons/medal';
import Moon from '@lucide/svelte/icons/moon';
import Palette from '@lucide/svelte/icons/palette';
import PenTool from '@lucide/svelte/icons/pen-tool';
import Rocket from '@lucide/svelte/icons/rocket';
import Scissors from '@lucide/svelte/icons/scissors';
import Shield from '@lucide/svelte/icons/shield';
import ShieldCheck from '@lucide/svelte/icons/shield-check';
import Snowflake from '@lucide/svelte/icons/snowflake';
import Sparkles from '@lucide/svelte/icons/sparkles';
import Star from '@lucide/svelte/icons/star';
import Sun from '@lucide/svelte/icons/sun';
import Trophy from '@lucide/svelte/icons/trophy';
import Tv from '@lucide/svelte/icons/tv';
import UserCheck from '@lucide/svelte/icons/user-check';
import UserX from '@lucide/svelte/icons/user-x';
import Users from '@lucide/svelte/icons/users';
import Wrench from '@lucide/svelte/icons/wrench';
import Zap from '@lucide/svelte/icons/zap';

export const LABEL_ICONS: Record<string, Component<{ size?: number | string; 'aria-hidden'?: boolean | 'true' | 'false'; class?: string }>> = {
	'award': Award,
	'badge-check': BadgeCheck,
	'ban': Ban,
	'bookmark': Bookmark,
	'bot': Bot,
	'bug': Bug,
	'camera': Camera,
	'captions': Captions,
	'circle-pause': CirclePause,
	'clapperboard': Clapperboard,
	'clock': Clock,
	'coffee': Coffee,
	'crown': Crown,
	'eye': Eye,
	'film': Film,
	'flag': Flag,
	'flame': Flame,
	'gem': Gem,
	'ghost': Ghost,
	'globe': Globe,
	'graduation-cap': GraduationCap,
	'hammer': Hammer,
	'hand-heart': HandHeart,
	'headphones': Headphones,
	'heart': Heart,
	'hourglass': Hourglass,
	'languages': Languages,
	'leaf': Leaf,
	'medal': Medal,
	'moon': Moon,
	'palette': Palette,
	'pen-tool': PenTool,
	'rocket': Rocket,
	'scissors': Scissors,
	'shield': Shield,
	'shield-check': ShieldCheck,
	'snowflake': Snowflake,
	'sparkles': Sparkles,
	'star': Star,
	'sun': Sun,
	'trophy': Trophy,
	'tv': Tv,
	'user-check': UserCheck,
	'user-x': UserX,
	'users': Users,
	'wrench': Wrench,
	'zap': Zap,
};

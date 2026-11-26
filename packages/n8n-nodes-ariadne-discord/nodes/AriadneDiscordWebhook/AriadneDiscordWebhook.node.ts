import { readFile } from 'node:fs/promises';
import type {
	IDataObject,
	IExecuteFunctions,
	INodeExecutionData,
	INodeType,
	INodeTypeDescription,
	IRequestOptions,
} from 'n8n-workflow';
import { NodeOperationError } from 'n8n-workflow';

const DEFAULT_CONFIG_PATH = '/home/node/.n8n-files/following/following-config.json';
const WEBHOOK_PATH = /^\/api\/webhooks\/\d{10,25}\/[A-Za-z0-9._-]{20,200}$/;
const CHANNEL_ID = /^\d{15,22}$/;
const SAFE_RESPONSE_FIELDS = ['id', 'channel_id', 'timestamp', 'retry_after'];
const SAFE_RATE_HEADERS = ['retry-after', 'x-ratelimit-remaining', 'x-ratelimit-reset-after', 'x-ratelimit-reset'];
const MAX_CONFIG_BYTES = 5_000_000;

interface FollowingConfig {
	version: number;
	stage3_activated_at: string;
	sources: IDataObject[];
	destinations: IDataObject[];
	webhooks: Record<string, unknown>;
}

export function validateWebhookUrl(value: unknown): string {
	if (typeof value !== 'string') throw new Error('invalid webhook URL');
	const raw = value.trim();
	let url: URL;
	try {
		url = new URL(raw);
	} catch {
		throw new Error('invalid webhook URL');
	}
	if (
		url.protocol !== 'https:' ||
		url.hostname !== 'discord.com' ||
		url.username ||
		url.password ||
		url.port ||
		url.search ||
		url.hash ||
		!WEBHOOK_PATH.test(url.pathname)
	) {
		throw new Error('invalid webhook URL');
	}
	return raw;
}

function safeObject(value: unknown, fields: string[], sensitiveValues: string[] = []): IDataObject {
	if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
	const input = value as IDataObject;
	const output: IDataObject = {};
	for (const field of fields) {
		const item = input[field];
		if (item === undefined) continue;
		if (typeof item === 'string' && sensitiveValues.some((sensitive) => sensitive && item.includes(sensitive))) continue;
		output[field] = item;
	}
	return output;
}

function parseState(value: unknown): IDataObject {
	if (typeof value !== 'string') throw new Error('invalid delivery state');
	try {
		const parsed: unknown = JSON.parse(value);
		if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error();
		return parsed as IDataObject;
	} catch {
		throw new Error('invalid delivery state');
	}
}

function validatePayload(value: unknown): IDataObject {
	if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('invalid payload');
	const payload = value as IDataObject;
	const mentions = payload.allowed_mentions as IDataObject | undefined;
	if (
		payload.flags !== 32768 ||
		!mentions ||
		JSON.stringify(mentions) !== JSON.stringify({ parse: [] }) ||
		!Array.isArray(payload.components) ||
		payload.components.length === 0 ||
		['content', 'embeds', 'poll', 'files'].some((key) => key in payload)
	) {
		throw new Error('invalid Components V2 payload');
	}
	return payload;
}

function publicRegistry(config: FollowingConfig): IDataObject {
	if (
		config?.version !== 1 ||
		!Array.isArray(config.sources) ||
		!Array.isArray(config.destinations) ||
		typeof config.stage3_activated_at !== 'string'
	) throw new Error('Following configuration is invalid');
	const destinations = config.destinations.flatMap((item) => {
		const id = item.id;
		const channelId = item.discord_channel_id;
		if (typeof id !== 'string' || !CHANNEL_ID.test(String(channelId || ''))) return [];
		return [{ id, name: String(item.name || id), discord_channel_id: String(channelId) }];
	});
	const destinationIds = new Set(destinations.map((item) => item.id));
	const sources = config.sources.flatMap((source) => {
		if (
			typeof source.id !== 'string' ||
			!/^UC[A-Za-z0-9_-]{22}$/.test(source.id) ||
			typeof source.destination !== 'string' ||
			!destinationIds.has(source.destination)
		) return [];
		const destination = destinations.find((item) => item.id === source.destination)!;
		return [{
			id: source.id,
			name: String(source.name || source.id),
			friendly_name: typeof source.friendly_name === 'string' ? source.friendly_name : null,
			destination: source.destination,
			enabled: source.enabled === true,
			video_id: typeof source.video_id === 'string' ? source.video_id : null,
			published_at: typeof source.published_at === 'string' ? source.published_at : null,
			discord_channel_id: destination.discord_channel_id,
		}];
	});
	if (sources.length !== config.sources.length || !sources.length) throw new Error('Following source configuration is invalid');
	return { version: 1, stage3_activated_at: config.stage3_activated_at, sources, destinations };
}

async function readConfig(): Promise<FollowingConfig> {
	const path = process.env.ARIADNE_FOLLOWING_CONFIG_PATH || DEFAULT_CONFIG_PATH;
	let bytes: Buffer;
	try {
		bytes = await readFile(path);
	} catch (error) {
		const rawCode = error && typeof error === 'object' && 'code' in error ? error.code : undefined;
		const safeCode = ['EACCES', 'ENOENT', 'ENOTDIR', 'EISDIR', 'EIO'].includes(String(rawCode))
			? String(rawCode)
			: 'UNKNOWN';
		throw new Error(`Following configuration file could not be read (${safeCode}).`);
	}
	if (bytes.byteLength > MAX_CONFIG_BYTES) throw new Error('Following configuration exceeds the size limit.');
	try {
		return JSON.parse(bytes.toString('utf8')) as FollowingConfig;
	} catch {
		throw new Error('Following configuration contains invalid JSON.');
	}
}

function safeConfigFailure(error: unknown): string {
	const message = error instanceof Error ? error.message : '';
	if (/^Following configuration file could not be read \((?:EACCES|ENOENT|ENOTDIR|EISDIR|EIO|UNKNOWN)\)\.$/.test(message)) {
		return message;
	}
	if (message === 'Following configuration exceeds the size limit.' || message === 'Following configuration contains invalid JSON.') {
		return message;
	}
	return 'Following configuration is unavailable.';
}

function failedBeforeSend(item: INodeExecutionData, index: number, error: string): INodeExecutionData {
	return {
		json: { ...item.json, statusCode: 0, error, preSendFailure: true },
		...(item ? { pairedItem: { item: index } } : {}),
	};
}

export class AriadneDiscordWebhook implements INodeType {
	description: INodeTypeDescription = {
		displayName: 'Ariadne Discord Webhook',
		name: 'ariadneDiscordWebhook',
		group: ['output'],
		version: 1,
		description: 'Read Ariadne Following config and deliver cards through configured Discord webhooks',
		defaults: { name: 'Ariadne Discord Webhook' },
		inputs: ['main'],
		outputs: ['main'],
		properties: [
			{
				displayName: 'Operation',
				name: 'operation',
				type: 'options',
				options: [
					{ name: 'Read Following Registry', value: 'readRegistry' },
					{ name: 'Send Card', value: 'send' },
					{ name: 'Inspect Webhook Destination', value: 'inspect' },
				],
				default: 'send',
				description: 'The registry output never includes webhook credentials; send results contain only safe Discord metadata.',
			},
			{
				displayName: 'Destination',
				name: 'destination',
				type: 'string',
				default: '',
				placeholder: 'news_…',
				description: 'Used only by Inspect Webhook Destination. Send Card reads the destination from each candidate.',
				displayOptions: { show: { operation: ['inspect'] } },
			},
		],
	};

	async execute(this: IExecuteFunctions): Promise<INodeExecutionData[][]> {
		const items = this.getInputData();
		const operation = this.getNodeParameter('operation', 0, 'send') as string;
		let config: FollowingConfig;
		try {
			config = await readConfig();
		} catch (error) {
			const reason = safeConfigFailure(error);
			if (operation === 'readRegistry') {
				const errorCode = reason.match(/\((EACCES|ENOENT|ENOTDIR|EISDIR|EIO|UNKNOWN)\)/)?.[1];
				const message = 'The Synology Following configuration file could not be read.';
				const description = errorCode ? `Filesystem error code: ${errorCode}` : reason;
				throw new NodeOperationError(this.getNode(), new Error(message), { message, description });
			}
			return [items.map((item, index) => failedBeforeSend(item, index, reason))];
		}

		if (operation === 'readRegistry') {
			try {
				return [[{ json: publicRegistry(config) }]];
			} catch {
				throw new NodeOperationError(this.getNode(), 'The Synology Following source and destination lists are invalid.');
			}
		}

		if (operation !== 'send' && operation !== 'inspect') {
			throw new NodeOperationError(this.getNode(), 'Unsupported Discord webhook operation.');
		}

		const output: INodeExecutionData[] = [];
		const destinations = new Map(
			config.destinations
				.filter((destination) => typeof destination.id === 'string')
				.map((destination) => [String(destination.id), destination]),
		);
		const limit = operation === 'inspect' ? Math.max(items.length, 1) : items.length;
		for (let index = 0; index < limit; index++) {
			const item = items[index] || { json: {} };
			const state = operation === 'send' ? (() => { try { return parseState(item.json.state_json); } catch { return null; } })() : null;
			const destinationId = operation === 'send'
				? (typeof state?.destination === 'string' ? state.destination : '')
				: String(this.getNodeParameter('destination', index, '') || '');
			const destination = destinations.get(destinationId);
			if (!destination || !CHANNEL_ID.test(String(destination.discord_channel_id || ''))) {
				output.push(failedBeforeSend(item, index, 'Destination is not configured'));
				continue;
			}

			let webhookUrl: string;
			try {
				webhookUrl = validateWebhookUrl(config.webhooks?.[destinationId]);
			} catch {
				output.push(failedBeforeSend(item, index, 'Destination credential is unavailable or invalid'));
				continue;
			}

			let body: IDataObject | undefined;
			let method: IRequestOptions['method'] = 'GET';
			if (operation === 'send') {
				try {
					if (!state || String(state.discord_channel_id || '') !== String(destination.discord_channel_id)) throw new Error();
					body = validatePayload(state.payload);
				} catch {
					output.push(failedBeforeSend(item, index, 'Delivery candidate is invalid for its configured destination'));
					continue;
				}
				method = 'POST';
			}

			const request: IRequestOptions = {
				method,
				url: operation === 'send' ? `${webhookUrl}?wait=true&with_components=true` : webhookUrl,
				body,
				json: true,
				resolveWithFullResponse: true,
				simple: false,
				timeout: 20_000,
			};
			let response: IDataObject;
			try {
				response = (await this.helpers.request(request)) as IDataObject;
			} catch {
				output.push({
					json: { ...item.json, statusCode: 0, error: 'Discord request failed; the delivery outcome may be uncertain.' },
					...(items[index] ? { pairedItem: { item: index } } : {}),
				});
				continue;
			}

			const statusCode = Number(response.statusCode || response.status || 0);
			const webhookToken = new URL(webhookUrl).pathname.split('/').pop() || '';
			const sensitiveValues = [webhookUrl, webhookToken];
			const safeBody = safeObject(response.body, operation === 'inspect' ? ['id', 'channel_id', 'name', 'type'] : SAFE_RESPONSE_FIELDS, sensitiveValues);
			const safeHeaders = safeObject(response.headers, SAFE_RATE_HEADERS, sensitiveValues);
			output.push({
				json: operation === 'inspect'
					? { statusCode, body: safeBody, headers: safeHeaders }
					: { ...item.json, statusCode, body: safeBody, headers: safeHeaders },
				...(items[index] ? { pairedItem: { item: index } } : {}),
			});
			if (operation === 'inspect') break;
		}
		return [output];
	}
}

struct DecalData {
	mat4 xform; //to decal transform
	vec3 inv_extents;
	float albedo_mix;
	vec4 albedo_rect;
	vec4 normal_rect;
	vec4 orm_rect;
	vec4 emission_rect;
	vec4 modulate;
	float emission_energy;
	uint mask;
	float upper_fade;
	float lower_fade;
	mat3x4 normal_xform;
	vec3 normal;
	float normal_fade;
};

// How much the material's own emission changes when decals change its albedo.
// Materials may write light they gather themselves as `EMISSION = ALBEDO * light`. The decals must
// cover that light as they cover the lit surface, so it is worked out again and laid on the new
// albedo. Emission far over what the albedo could send back is a real emitter and stays as it is.
vec3 decal_emission_change(vec3 emission, vec3 albedo_before, vec3 albedo_after) {
	vec3 light = emission / max(albedo_before, vec3(1e-4));
	float gathered = 1.0 - smoothstep(8.0, 16.0, max(light.r, max(light.g, light.b)));
	return (light * albedo_after - emission) * gathered;
}

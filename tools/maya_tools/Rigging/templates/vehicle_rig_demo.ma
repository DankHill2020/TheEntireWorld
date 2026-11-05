//Maya ASCII 2023 scene
//Name: vehicle_rig_demo.ma
//Last modified: Sun, Nov 01, 2026 08:05:56 AM
//Codeset: 1252
requires maya "2023";
currentUnit -l centimeter -a degree -t film;
fileInfo "application" "maya";
fileInfo "product" "Maya 2023";
fileInfo "version" "2023";
fileInfo "cutIdentifier" "202405151550-05a853e76d";
fileInfo "osv" "Windows 10 Home v2009 (Build: 19045)";
fileInfo "UUID" "22DA266E-4FD3-72FB-8FD5-A58081517105";
createNode transform -s -n "persp";
	rename -uid "1E290712-4774-DCA8-1357-4FB0C5949A95";
	setAttr ".v" no;
	setAttr ".t" -type "double3" 28 21 28 ;
	setAttr ".r" -type "double3" -27.938352729602379 44.999999999999972 -5.172681101354183e-14 ;
createNode camera -s -n "perspShape" -p "persp";
	rename -uid "DC671CA8-4078-650C-80AD-18B9EBD0854C";
	setAttr -k off ".v" no;
	setAttr ".fl" 34.999999999999993;
	setAttr ".coi" 44.82186966202994;
	setAttr ".imn" -type "string" "persp";
	setAttr ".den" -type "string" "persp_depth";
	setAttr ".man" -type "string" "persp_mask";
	setAttr ".hc" -type "string" "viewSet -p %camera";
createNode transform -s -n "top";
	rename -uid "15CAB0CA-4C50-22BC-91FC-9F81CB00518B";
	setAttr ".v" no;
	setAttr ".t" -type "double3" 0 1000.1 0 ;
	setAttr ".r" -type "double3" -90 0 0 ;
createNode camera -s -n "topShape" -p "top";
	rename -uid "5960AD7E-4452-34D5-77FA-149BF22B072D";
	setAttr -k off ".v" no;
	setAttr ".rnd" no;
	setAttr ".coi" 1000.1;
	setAttr ".ow" 30;
	setAttr ".imn" -type "string" "top";
	setAttr ".den" -type "string" "top_depth";
	setAttr ".man" -type "string" "top_mask";
	setAttr ".hc" -type "string" "viewSet -t %camera";
	setAttr ".o" yes;
createNode transform -s -n "front";
	rename -uid "42022422-44C5-C696-9FF1-C18D38C860CB";
	setAttr ".v" no;
	setAttr ".t" -type "double3" 0 0 1000.1 ;
createNode camera -s -n "frontShape" -p "front";
	rename -uid "A3872270-4159-EB54-4A17-C7A9F76F157E";
	setAttr -k off ".v" no;
	setAttr ".rnd" no;
	setAttr ".coi" 1000.1;
	setAttr ".ow" 30;
	setAttr ".imn" -type "string" "front";
	setAttr ".den" -type "string" "front_depth";
	setAttr ".man" -type "string" "front_mask";
	setAttr ".hc" -type "string" "viewSet -f %camera";
	setAttr ".o" yes;
createNode transform -s -n "side";
	rename -uid "CE730488-4827-06BE-CD86-F686CC7A7118";
	setAttr ".v" no;
	setAttr ".t" -type "double3" 1000.1 0 0 ;
	setAttr ".r" -type "double3" 0 90 0 ;
createNode camera -s -n "sideShape" -p "side";
	rename -uid "60BF202E-41AB-E965-D308-3C880B1BA2FF";
	setAttr -k off ".v" no;
	setAttr ".rnd" no;
	setAttr ".coi" 1000.1;
	setAttr ".ow" 30;
	setAttr ".imn" -type "string" "side";
	setAttr ".den" -type "string" "side_depth";
	setAttr ".man" -type "string" "side_mask";
	setAttr ".hc" -type "string" "viewSet -s %camera";
	setAttr ".o" yes;
createNode joint -n "vehicle_root_JNT";
	rename -uid "2381A6F1-4E63-5B3E-340D-439444878A1B";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcVehicleSchema" -ln "tcVehicleSchema" -dt "string";
	addAttr -ci true -sn "tcTemplateVersion" -ln "tcTemplateVersion" -at "long";
	addAttr -ci true -sn "tcUpAxis" -ln "tcUpAxis" -dt "string";
	addAttr -ci true -sn "tcForwardAxis" -ln "tcForwardAxis" -dt "string";
	addAttr -ci true -sn "tcRightAxis" -ln "tcRightAxis" -dt "string";
	addAttr -ci true -sn "tcSceneLinearUnit" -ln "tcSceneLinearUnit" -dt "string";
	addAttr -ci true -sn "tcPortableLinearUnit" -ln "tcPortableLinearUnit" -dt "string";
	addAttr -ci true -sn "tcGroundQuery" -ln "tcGroundQuery" -dt "string";
	addAttr -ci true -sn "tcTransferPolicy" -ln "tcTransferPolicy" -dt "string";
	addAttr -ci true -sn "tcVehicleDefinition" -ln "tcVehicleDefinition" -dt "string";
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 8;
	setAttr ".tcVehicleRole" -type "string" "root";
	setAttr ".tcVehicleSchema" -type "string" "tech_connector.vehicle_rig.v1";
	setAttr ".tcTemplateVersion" 1;
	setAttr ".tcUpAxis" -type "string" "Y";
	setAttr ".tcForwardAxis" -type "string" "Z";
	setAttr ".tcRightAxis" -type "string" "X";
	setAttr ".tcSceneLinearUnit" -type "string" "centimeter";
	setAttr ".tcPortableLinearUnit" -type "string" "meter";
	setAttr ".tcGroundQuery" -type "string" "raycast";
	setAttr ".tcTransferPolicy" -type "string" "reconstruct_live_solver_or_bake_animation";
	setAttr ".tcVehicleDefinition" -type "string" (
		"{\"chassis_joint\":\"vehicle_chassis_JNT\",\"coordinate_system\":{\"forward\":\"Z\",\"right\":\"X\",\"unit\":\"meter\",\"up\":\"Y\"},\"root_joint\":\"vehicle_root_JNT\",\"schema\":\"tech_connector.vehicle_rig.v1\",\"version\":1,\"wheels\":[{\"axle\":\"front\",\"braked\":true,\"contact_joint\":\"front_left_contact_JNT\",\"driven\":false,\"id\":\"front_left\",\"mount_joint\":\"front_left_mount_JNT\",\"mount_m\":[-0.8,0.05,1.2],\"radius_m\":0.34,\"steerable\":true,\"suspension_rest_length_m\":0.36,\"suspension_travel_m\":0.18,\"wheel_joint\":\"front_left_wheel_JNT\"},{\"axle\":\"front\",\"braked\":true,\"contact_joint\":\"front_right_contact_JNT\",\"driven\":false,\"id\":\"front_right\",\"mount_joint\":\"front_right_mount_JNT\",\"mount_m\":[0.8,0.05,1.2],\"radius_m\":0.34,\"steerable\":true,\"suspension_rest_length_m\":0.36,\"suspension_travel_m\":0.18,\"wheel_joint\":\"front_right_wheel_JNT\"},{\"axle\":\"rear\",\"braked\":true,\"contact_joint\":\"rear_left_contact_JNT\",\"driven\":true,\"id\":\"rear_left\",\"mount_joint\":\"rear_left_mount_JNT\",\"mount_m\":[-0.8,0.05,-1.2],\"radius_m\":0.34,\"steerable\":false,\"suspension_rest_length_m\":0.36,\"suspension_travel_m\":0.18,\"wheel_joint\":\"rear_left_wheel_JNT\"},{\"axle\":\"rear\",\"braked\":true,\"contact_joint\":\"rear_right_contact_JNT\",\"driven\":true,\"id\":\"rear_right\",\"mount_joint\":\"rear_right_mount_JNT\",\"mount_m\":[0.8,0.05,-1.2],\"radius_m\":0.34,\"steerable\":false,\"suspension_rest_length_m\":0.36,\"suspension_travel_m\":0.18,\"wheel_joint\":\"rear_right_wheel_JNT\"}]}");
createNode joint -n "vehicle_chassis_JNT" -p "vehicle_root_JNT";
	rename -uid "EF36BD98-491E-E330-3FE7-CCBFD8CB3A13";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -k true -sn "tcMassKg" -ln "tcMassKg" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcMaximumSteerAngleDeg" -ln "tcMaximumSteerAngleDeg" 
		-min 0 -at "double";
	addAttr -ci true -k true -sn "tcEngineForceN" -ln "tcEngineForceN" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcAerodynamicDrag" -ln "tcAerodynamicDrag" -min 0 
		-at "double";
	addAttr -ci true -k true -sn "tcRollingResistance" -ln "tcRollingResistance" -min 
		0 -at "double";
	addAttr -ci true -k true -sn "tcAntiRollStiffness" -ln "tcAntiRollStiffness" -min 
		0 -at "double";
	addAttr -ci true -k true -sn "tcCenterOfMassOffsetXM" -ln "tcCenterOfMassOffsetXM" 
		-at "double";
	addAttr -ci true -k true -sn "tcCenterOfMassOffsetYM" -ln "tcCenterOfMassOffsetYM" 
		-at "double";
	addAttr -ci true -k true -sn "tcCenterOfMassOffsetZM" -ln "tcCenterOfMassOffsetZM" 
		-at "double";
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 7;
	setAttr ".tcVehicleRole" -type "string" "chassis";
	setAttr -k on ".tcMassKg" 1350;
	setAttr -k on ".tcMaximumSteerAngleDeg" 32;
	setAttr -k on ".tcEngineForceN" 8500;
	setAttr -k on ".tcAerodynamicDrag" 0.34;
	setAttr -k on ".tcRollingResistance" 0.015;
	setAttr -k on ".tcAntiRollStiffness" 7500;
	setAttr -k on ".tcCenterOfMassOffsetYM" -0.35;
createNode joint -n "front_left_mount_JNT" -p "vehicle_chassis_JNT";
	rename -uid "79695C78-491A-6235-AF78-3997CD1BADE2";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	addAttr -ci true -sn "tcAxle" -ln "tcAxle" -dt "string";
	addAttr -ci true -sn "tcCollisionMask" -ln "tcCollisionMask" -dt "string";
	addAttr -ci true -k true -sn "tcRadiusM" -ln "tcRadiusM" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcSuspensionRestLengthM" -ln "tcSuspensionRestLengthM" 
		-min 0 -at "double";
	addAttr -ci true -k true -sn "tcSuspensionTravelM" -ln "tcSuspensionTravelM" -min 
		0 -at "double";
	addAttr -ci true -k true -sn "tcSpringStiffness" -ln "tcSpringStiffness" -min 0 
		-at "double";
	addAttr -ci true -k true -sn "tcSpringDamping" -ln "tcSpringDamping" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcBrakeTorqueNm" -ln "tcBrakeTorqueNm" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcSteerable" -ln "tcSteerable" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "tcDriven" -ln "tcDriven" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "tcBraked" -ln "tcBraked" -min 0 -max 1 -at "bool";
	setAttr ".t" -type "double3" -80 5 120 ;
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 4;
	setAttr ".tcVehicleRole" -type "string" "wheel_mount";
	setAttr ".tcWheelId" -type "string" "front_left";
	setAttr ".tcAxle" -type "string" "front";
	setAttr ".tcCollisionMask" -type "string" "world_static";
	setAttr -k on ".tcRadiusM" 0.34;
	setAttr -k on ".tcSuspensionRestLengthM" 0.36;
	setAttr -k on ".tcSuspensionTravelM" 0.18;
	setAttr -k on ".tcSpringStiffness" 32000;
	setAttr -k on ".tcSpringDamping" 4200;
	setAttr -k on ".tcBrakeTorqueNm" 1800;
	setAttr -k on ".tcSteerable" yes;
	setAttr -k on ".tcBraked" yes;
createNode joint -n "front_left_wheel_JNT" -p "front_left_mount_JNT";
	rename -uid "B3AAA6BD-46F2-2500-E7D6-51B40B59A861";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 5;
	setAttr ".tcVehicleRole" -type "string" "wheel";
	setAttr ".tcWheelId" -type "string" "front_left";
createNode joint -n "front_left_contact_JNT" -p "front_left_wheel_JNT";
	rename -uid "57909D01-437E-9B3D-F5C4-FFB314A238EE";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".t" -type "double3" 0 -34.000000000000014 0 ;
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 2;
	setAttr ".tcVehicleRole" -type "string" "ground_contact";
	setAttr ".tcWheelId" -type "string" "front_left";
createNode parentConstraint -n "front_left_wheel_parentConstraint" -p "front_left_wheel_JNT";
	rename -uid "C5FC30BE-489B-3061-A58D-4CBE8178D56B";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "front_left_wheel_CTRLW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" 0 -35.999999999999993 0 ;
	setAttr -k on ".w0";
createNode joint -n "front_right_mount_JNT" -p "vehicle_chassis_JNT";
	rename -uid "7FB266AF-49BD-C69E-2ADE-83BA92267F30";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	addAttr -ci true -sn "tcAxle" -ln "tcAxle" -dt "string";
	addAttr -ci true -sn "tcCollisionMask" -ln "tcCollisionMask" -dt "string";
	addAttr -ci true -k true -sn "tcRadiusM" -ln "tcRadiusM" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcSuspensionRestLengthM" -ln "tcSuspensionRestLengthM" 
		-min 0 -at "double";
	addAttr -ci true -k true -sn "tcSuspensionTravelM" -ln "tcSuspensionTravelM" -min 
		0 -at "double";
	addAttr -ci true -k true -sn "tcSpringStiffness" -ln "tcSpringStiffness" -min 0 
		-at "double";
	addAttr -ci true -k true -sn "tcSpringDamping" -ln "tcSpringDamping" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcBrakeTorqueNm" -ln "tcBrakeTorqueNm" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcSteerable" -ln "tcSteerable" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "tcDriven" -ln "tcDriven" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "tcBraked" -ln "tcBraked" -min 0 -max 1 -at "bool";
	setAttr ".t" -type "double3" 80 5 120 ;
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 4;
	setAttr ".tcVehicleRole" -type "string" "wheel_mount";
	setAttr ".tcWheelId" -type "string" "front_right";
	setAttr ".tcAxle" -type "string" "front";
	setAttr ".tcCollisionMask" -type "string" "world_static";
	setAttr -k on ".tcRadiusM" 0.34;
	setAttr -k on ".tcSuspensionRestLengthM" 0.36;
	setAttr -k on ".tcSuspensionTravelM" 0.18;
	setAttr -k on ".tcSpringStiffness" 32000;
	setAttr -k on ".tcSpringDamping" 4200;
	setAttr -k on ".tcBrakeTorqueNm" 1800;
	setAttr -k on ".tcSteerable" yes;
	setAttr -k on ".tcBraked" yes;
createNode joint -n "front_right_wheel_JNT" -p "front_right_mount_JNT";
	rename -uid "079C8A1E-44F0-84AE-64C5-268141AD0E14";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 5;
	setAttr ".tcVehicleRole" -type "string" "wheel";
	setAttr ".tcWheelId" -type "string" "front_right";
createNode joint -n "front_right_contact_JNT" -p "front_right_wheel_JNT";
	rename -uid "D3395F68-4BC5-C111-4CDE-7AACD8E15093";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".t" -type "double3" 0 -34.000000000000014 0 ;
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 2;
	setAttr ".tcVehicleRole" -type "string" "ground_contact";
	setAttr ".tcWheelId" -type "string" "front_right";
createNode parentConstraint -n "front_right_wheel_parentConstraint" -p "front_right_wheel_JNT";
	rename -uid "80629A17-4F57-D200-4011-E4A6C8F95F87";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "front_right_wheel_CTRLW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" 0 -35.999999999999993 0 ;
	setAttr -k on ".w0";
createNode joint -n "rear_left_mount_JNT" -p "vehicle_chassis_JNT";
	rename -uid "2E1DE0DB-48EF-F5C1-6F18-3DA92A734A92";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	addAttr -ci true -sn "tcAxle" -ln "tcAxle" -dt "string";
	addAttr -ci true -sn "tcCollisionMask" -ln "tcCollisionMask" -dt "string";
	addAttr -ci true -k true -sn "tcRadiusM" -ln "tcRadiusM" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcSuspensionRestLengthM" -ln "tcSuspensionRestLengthM" 
		-min 0 -at "double";
	addAttr -ci true -k true -sn "tcSuspensionTravelM" -ln "tcSuspensionTravelM" -min 
		0 -at "double";
	addAttr -ci true -k true -sn "tcSpringStiffness" -ln "tcSpringStiffness" -min 0 
		-at "double";
	addAttr -ci true -k true -sn "tcSpringDamping" -ln "tcSpringDamping" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcBrakeTorqueNm" -ln "tcBrakeTorqueNm" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcSteerable" -ln "tcSteerable" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "tcDriven" -ln "tcDriven" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "tcBraked" -ln "tcBraked" -min 0 -max 1 -at "bool";
	setAttr ".t" -type "double3" -80 5 -120 ;
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 4;
	setAttr ".tcVehicleRole" -type "string" "wheel_mount";
	setAttr ".tcWheelId" -type "string" "rear_left";
	setAttr ".tcAxle" -type "string" "rear";
	setAttr ".tcCollisionMask" -type "string" "world_static";
	setAttr -k on ".tcRadiusM" 0.34;
	setAttr -k on ".tcSuspensionRestLengthM" 0.36;
	setAttr -k on ".tcSuspensionTravelM" 0.18;
	setAttr -k on ".tcSpringStiffness" 32000;
	setAttr -k on ".tcSpringDamping" 4200;
	setAttr -k on ".tcBrakeTorqueNm" 1800;
	setAttr -k on ".tcDriven" yes;
	setAttr -k on ".tcBraked" yes;
createNode joint -n "rear_left_wheel_JNT" -p "rear_left_mount_JNT";
	rename -uid "B1556BD2-4FF5-635A-7AAE-F7B83C41BEF7";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 5;
	setAttr ".tcVehicleRole" -type "string" "wheel";
	setAttr ".tcWheelId" -type "string" "rear_left";
createNode joint -n "rear_left_contact_JNT" -p "rear_left_wheel_JNT";
	rename -uid "B812A9A7-4F3B-B17C-ACAD-77B7776DB3A7";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".t" -type "double3" 0 -34.000000000000014 0 ;
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 2;
	setAttr ".tcVehicleRole" -type "string" "ground_contact";
	setAttr ".tcWheelId" -type "string" "rear_left";
createNode parentConstraint -n "rear_left_wheel_parentConstraint" -p "rear_left_wheel_JNT";
	rename -uid "C3F0E50E-4AB0-8DF1-3922-9FB6A26DD3CD";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "rear_left_wheel_CTRLW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" 0 -35.999999999999993 0 ;
	setAttr -k on ".w0";
createNode joint -n "rear_right_mount_JNT" -p "vehicle_chassis_JNT";
	rename -uid "45195A6E-475D-2FB8-E910-6BA16220EE3F";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	addAttr -ci true -sn "tcAxle" -ln "tcAxle" -dt "string";
	addAttr -ci true -sn "tcCollisionMask" -ln "tcCollisionMask" -dt "string";
	addAttr -ci true -k true -sn "tcRadiusM" -ln "tcRadiusM" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcSuspensionRestLengthM" -ln "tcSuspensionRestLengthM" 
		-min 0 -at "double";
	addAttr -ci true -k true -sn "tcSuspensionTravelM" -ln "tcSuspensionTravelM" -min 
		0 -at "double";
	addAttr -ci true -k true -sn "tcSpringStiffness" -ln "tcSpringStiffness" -min 0 
		-at "double";
	addAttr -ci true -k true -sn "tcSpringDamping" -ln "tcSpringDamping" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcBrakeTorqueNm" -ln "tcBrakeTorqueNm" -min 0 -at "double";
	addAttr -ci true -k true -sn "tcSteerable" -ln "tcSteerable" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "tcDriven" -ln "tcDriven" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "tcBraked" -ln "tcBraked" -min 0 -max 1 -at "bool";
	setAttr ".t" -type "double3" 80 5 -120 ;
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 4;
	setAttr ".tcVehicleRole" -type "string" "wheel_mount";
	setAttr ".tcWheelId" -type "string" "rear_right";
	setAttr ".tcAxle" -type "string" "rear";
	setAttr ".tcCollisionMask" -type "string" "world_static";
	setAttr -k on ".tcRadiusM" 0.34;
	setAttr -k on ".tcSuspensionRestLengthM" 0.36;
	setAttr -k on ".tcSuspensionTravelM" 0.18;
	setAttr -k on ".tcSpringStiffness" 32000;
	setAttr -k on ".tcSpringDamping" 4200;
	setAttr -k on ".tcBrakeTorqueNm" 1800;
	setAttr -k on ".tcDriven" yes;
	setAttr -k on ".tcBraked" yes;
createNode joint -n "rear_right_wheel_JNT" -p "rear_right_mount_JNT";
	rename -uid "C0F1A873-4E1B-2F01-8F7D-C0A494004EA8";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 5;
	setAttr ".tcVehicleRole" -type "string" "wheel";
	setAttr ".tcWheelId" -type "string" "rear_right";
createNode joint -n "rear_right_contact_JNT" -p "rear_right_wheel_JNT";
	rename -uid "62A88E2C-4461-02D5-6781-D68C1D39E8A7";
	addAttr -ci true -sn "tcVehicleRole" -ln "tcVehicleRole" -dt "string";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".t" -type "double3" 0 -34.000000000000014 0 ;
	setAttr ".mnrl" -type "double3" -360 -360 -360 ;
	setAttr ".mxrl" -type "double3" 360 360 360 ;
	setAttr ".radi" 2;
	setAttr ".tcVehicleRole" -type "string" "ground_contact";
	setAttr ".tcWheelId" -type "string" "rear_right";
createNode parentConstraint -n "rear_right_wheel_parentConstraint" -p "rear_right_wheel_JNT";
	rename -uid "D8DB23C1-4A22-DB5B-B7A0-7DBB7C7BDF5C";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "rear_right_wheel_CTRLW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" 0 -35.999999999999993 0 ;
	setAttr -k on ".w0";
createNode parentConstraint -n "vehicle_chassis_parentConstraint" -p "vehicle_chassis_JNT";
	rename -uid "E5AC684F-408E-7045-ECFD-5AB99A3D4237";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "vehicle_chassis_CTRLW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".lr" -type "double3" 1.615649835199285 3.8825130388958935e-19 -0.17713575570802037 ;
	setAttr ".rst" -type "double3" 0 65 0 ;
	setAttr -k on ".w0";
createNode parentConstraint -n "vehicle_root_parentConstraint" -p "vehicle_root_JNT";
	rename -uid "A79C359C-4D79-AA64-54B6-8A8D99BD40F8";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "vehicle_global_CTRLW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr -k on ".w0";
createNode transform -n "vehicle_RIG";
	rename -uid "3DE29962-4746-F7F7-419F-41A88D33B5E0";
	addAttr -ci true -sn "tcVehicleRigSchema" -ln "tcVehicleRigSchema" -dt "string";
	addAttr -ci true -sn "tcPortableRootJoint" -ln "tcPortableRootJoint" -dt "string";
	addAttr -ci true -sn "tcGroundMeshes" -ln "tcGroundMeshes" -dt "string";
	addAttr -ci true -k true -sn "groundDetection" -ln "groundDetection" -min 0 -max 
		1 -at "bool";
	addAttr -ci true -k true -sn "alignWheelsToGround" -ln "alignWheelsToGround" -min 
		0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "liveGroundEvaluation" -ln "liveGroundEvaluation" -min 
		0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "autoWheelSpin" -ln "autoWheelSpin" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "debugGroundRays" -ln "debugGroundRays" -min 0 -max 
		1 -at "bool";
	addAttr -ci true -k true -sn "minimumGroundNormal" -ln "minimumGroundNormal" -min 
		0 -max 1 -at "double";
	addAttr -ci true -k true -sn "wheelRollMultiplier" -ln "wheelRollMultiplier" -at "double";
	addAttr -ci true -k true -sn "groundOffset" -ln "groundOffset" -at "double";
	addAttr -ci true -sn "tcGlobalControl" -ln "tcGlobalControl" -dt "string";
	addAttr -ci true -sn "tcChassisControl" -ln "tcChassisControl" -dt "string";
	addAttr -ci true -sn "tcChassisGroundZero" -ln "tcChassisGroundZero" -dt "string";
	addAttr -ci true -sn "tcChassisGroundDriver" -ln "tcChassisGroundDriver" -dt "string";
	addAttr -ci true -sn "tcAutoSteerInitialized" -ln "tcAutoSteerInitialized" -min 
		0 -max 1 -at "bool";
	addAttr -ci true -sn "tcAutoSteerPreviousX" -ln "tcAutoSteerPreviousX" -at "double";
	addAttr -ci true -sn "tcAutoSteerPreviousY" -ln "tcAutoSteerPreviousY" -at "double";
	addAttr -ci true -sn "tcAutoSteerPreviousZ" -ln "tcAutoSteerPreviousZ" -at "double";
	addAttr -ci true -sn "tcAutoSteerPreviousForwardX" -ln "tcAutoSteerPreviousForwardX" 
		-at "double";
	addAttr -ci true -sn "tcAutoSteerPreviousForwardY" -ln "tcAutoSteerPreviousForwardY" 
		-at "double";
	addAttr -ci true -sn "tcAutoSteerPreviousForwardZ" -ln "tcAutoSteerPreviousForwardZ" 
		-at "double";
	addAttr -ci true -sn "tcAutoSteerLastTime" -ln "tcAutoSteerLastTime" -at "double";
	addAttr -ci true -sn "tcDriveInitialized" -ln "tcDriveInitialized" -min 0 -max 1 
		-at "bool";
	addAttr -ci true -sn "tcDrivePreviousX" -ln "tcDrivePreviousX" -at "double";
	addAttr -ci true -sn "tcDrivePreviousY" -ln "tcDrivePreviousY" -at "double";
	addAttr -ci true -sn "tcDrivePreviousZ" -ln "tcDrivePreviousZ" -at "double";
	addAttr -ci true -sn "tcDrivePreviousYaw" -ln "tcDrivePreviousYaw" -at "double";
	addAttr -ci true -sn "tcDriveLastTime" -ln "tcDriveLastTime" -at "double";
	addAttr -ci true -sn "tcWheelRigMap" -ln "tcWheelRigMap" -dt "string";
	setAttr ".tcVehicleRigSchema" -type "string" "tech_connector.vehicle_rig.maya.v1";
	setAttr ".tcPortableRootJoint" -type "string" "|vehicle_root_JNT";
	setAttr ".tcGroundMeshes" -type "string" "[\"|vehicle_demo_ground_GEO|vehicle_demo_ground_GEOShape\"]";
	setAttr -k on ".groundDetection" yes;
	setAttr -k on ".alignWheelsToGround" yes;
	setAttr -k on ".autoWheelSpin" yes;
	setAttr -k on ".debugGroundRays" yes;
	setAttr -k on ".minimumGroundNormal" 0.15;
	setAttr -k on ".wheelRollMultiplier" 1;
	setAttr ".tcGlobalControl" -type "string" "vehicle_global_CTRL";
	setAttr ".tcChassisControl" -type "string" "vehicle_chassis_CTRL";
	setAttr ".tcChassisGroundZero" -type "string" "vehicle_chassisGround_ZERO";
	setAttr ".tcChassisGroundDriver" -type "string" "vehicle_chassisGround_DRV";
	setAttr ".tcAutoSteerInitialized" yes;
	setAttr ".tcAutoSteerPreviousX" -0.00013322737589904616;
	setAttr ".tcAutoSteerPreviousY" 64.956906825478697;
	setAttr ".tcAutoSteerPreviousZ" -300.00121548695745;
	setAttr ".tcAutoSteerPreviousForwardX" -8.7166571042981048e-05;
	setAttr ".tcAutoSteerPreviousForwardY" -0.028194537594319915;
	setAttr ".tcAutoSteerPreviousForwardZ" 0.99960245120339286;
	setAttr ".tcAutoSteerLastTime" 1;
	setAttr ".tcDriveInitialized" yes;
	setAttr ".tcDrivePreviousZ" -300;
	setAttr ".tcDriveLastTime" 1;
	setAttr ".tcWheelRigMap" -type "string" (
		"[{\"axle\":\"front\",\"control\":\"front_left_wheel_CTRL\",\"ground_debug\":\"front_left_groundRay_DBG\",\"id\":\"front_left\",\"mount\":\"|vehicle_root_JNT|vehicle_chassis_JNT|front_left_mount_JNT\",\"side\":\"left\",\"spin_driver\":\"front_left_spin_DRV\",\"steer_driver\":\"front_left_steer_DRV\",\"suspension_driver\":\"front_left_suspension_DRV\",\"wheel_joint\":\"|vehicle_root_JNT|vehicle_chassis_JNT|front_left_mount_JNT|front_left_wheel_JNT\"},{\"axle\":\"front\",\"control\":\"front_right_wheel_CTRL\",\"ground_debug\":\"front_right_groundRay_DBG\",\"id\":\"front_right\",\"mount\":\"|vehicle_root_JNT|vehicle_chassis_JNT|front_right_mount_JNT\",\"side\":\"right\",\"spin_driver\":\"front_right_spin_DRV\",\"steer_driver\":\"front_right_steer_DRV\",\"suspension_driver\":\"front_right_suspension_DRV\",\"wheel_joint\":\"|vehicle_root_JNT|vehicle_chassis_JNT|front_right_mount_JNT|front_right_wheel_JNT\"},{\"axle\":\"rear\",\"control\":\"rear_left_wheel_CTRL\",\"ground_debug\":\"rear_left_groundRay_DBG\",\"id\":\"rear_left\",\"mount\":\"|vehicle_root_JNT|vehicle_chassis_JNT|rear_left_mount_JNT\",\"side\":\"left\",\"spin_driver\":\"rear_left_spin_DRV\",\"steer_driver\":\"rear_left_steer_DRV\",\"suspension_driver\":\"rear_left_suspension_DRV\",\"wheel_joint\":\"|vehicle_root_JNT|vehicle_chassis_JNT|rear_left_mount_JNT|rear_left_wheel_JNT\"},{\"axle\":\"rear\",\"control\":\"rear_right_wheel_CTRL\",\"ground_debug\":\"rear_right_groundRay_DBG\",\"id\":\"rear_right\",\"mount\":\"|vehicle_root_JNT|vehicle_chassis_JNT|rear_right_mount_JNT\",\"side\":\"right\",\"spin_driver\":\"rear_right_spin_DRV\",\"steer_driver\":\"rear_right_steer_DRV\",\"suspension_driver\":\"rear_right_suspension_DRV\",\"wheel_joint\":\"|vehicle_root_JNT|vehicle_chassis_JNT|rear_right_mount_JNT|rear_right_wheel_JNT\"}]");
createNode transform -n "vehicle_controls_GRP" -p "vehicle_RIG";
	rename -uid "1B0354D7-4370-C50D-BAA4-DE89955E4FC6";
createNode transform -n "vehicle_global_CTRL" -p "vehicle_controls_GRP";
	rename -uid "962E2B9B-4C25-AADE-528B-BFB39482F18A";
createNode nurbsCurve -n "curveShape1" -p "vehicle_global_CTRL";
	rename -uid "1FCBC1DD-45AC-2002-F262-92920577528C";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 14;
	setAttr ".cc" -type "nurbsCurve" 
		1 4 0 no 3
		5 0 1 2 3 4
		5
		-120 0 -168
		-120 0 168
		120 0 168
		120 0 -168
		-120 0 -168
		;
createNode transform -n "vehicle_chassisGround_ZERO" -p "vehicle_global_CTRL";
	rename -uid "8561C15A-416F-F3D2-CC90-B690B56E3154";
	setAttr ".t" -type "double3" 0 65 0 ;
createNode transform -n "vehicle_chassisGround_DRV" -p "vehicle_chassisGround_ZERO";
	rename -uid "5C04C216-4130-FD28-FB01-9584A94F4408";
	setAttr ".t" -type "double3" -0.00013322737589904616 -0.043093174521297378 -0.0012154869574500602 ;
	setAttr ".r" -type "double3" 1.6156498351992854 0 -0.17713575570802037 ;
createNode transform -n "vehicle_chassis_CTRL" -p "vehicle_chassisGround_DRV";
	rename -uid "20AC9B0C-4F1B-E54C-0A2B-FE9958935DEF";
	addAttr -ci true -k true -sn "steering" -ln "steering" -min -1 -max 1 -at "double";
	addAttr -ci true -k true -sn "throttle" -ln "throttle" -min -1 -max 1 -at "double";
	addAttr -ci true -k true -sn "brake" -ln "brake" -min 0 -max 1 -at "double";
	addAttr -ci true -k true -sn "maximumSteerAngle" -ln "maximumSteerAngle" -at "double";
	addAttr -ci true -k true -sn "ackermann" -ln "ackermann" -min 0 -max 1 -at "double";
	addAttr -ci true -k true -sn "autoSteering" -ln "autoSteering" -min 0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "autoSteerBlend" -ln "autoSteerBlend" -min 0 -max 1 
		-at "double";
	addAttr -ci true -sn "autoSteerAngle" -ln "autoSteerAngle" -at "double";
	addAttr -ci true -k true -sn "steeringDrivesMotion" -ln "steeringDrivesMotion" -min 
		0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "chassisGroundFollow" -ln "chassisGroundFollow" -min 
		0 -max 1 -at "bool";
	addAttr -ci true -k true -sn "chassisHeightFollow" -ln "chassisHeightFollow" -min 
		0 -max 1 -at "double";
	addAttr -ci true -k true -sn "chassisPitchFollow" -ln "chassisPitchFollow" -min 
		0 -max 1 -at "double";
	addAttr -ci true -k true -sn "chassisRollFollow" -ln "chassisRollFollow" -min 0 
		-max 1 -at "double";
	addAttr -ci true -k true -sn "maximumGroundAngle" -ln "maximumGroundAngle" -min 
		0 -max 89 -at "double";
	setAttr -k on ".steering";
	setAttr -k on ".maximumSteerAngle" 32;
	setAttr -k on ".ackermann" 1;
	setAttr -k on ".autoSteering" yes;
	setAttr -k on ".autoSteerBlend" 1;
	setAttr -k on ".steeringDrivesMotion" yes;
	setAttr -k on ".chassisGroundFollow" yes;
	setAttr -k on ".chassisHeightFollow" 1;
	setAttr -k on ".chassisPitchFollow" 0.65;
	setAttr -k on ".chassisRollFollow" 0.65;
	setAttr -k on ".maximumGroundAngle" 25;
createNode nurbsCurve -n "curveShape2" -p "vehicle_chassis_CTRL";
	rename -uid "1A64B36D-40C2-9F6B-A30F-15874CB0B284";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 17;
	setAttr ".cc" -type "nurbsCurve" 
		1 15 0 no 3
		16 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15
		16
		-92 -30 -150
		-92 -30 150
		92 -30 150
		92 -30 -150
		-92 -30 -150
		-92 30 -150
		-92 30 150
		92 30 150
		92 30 -150
		-92 30 -150
		-92 30 150
		-92 -30 150
		92 -30 150
		92 30 150
		92 30 -150
		92 -30 -150
		;
createNode transform -n "vehicle_solver_GRP" -p "vehicle_RIG";
	rename -uid "15D33CFC-4EB4-B728-93E9-838C1EBCDBD8";
createNode transform -n "front_left_suspension_DRV" -p "vehicle_solver_GRP";
	rename -uid "434AB95A-4CF6-A4AF-E28B-438EA9987314";
	setAttr ".s" -type "double3" 1 1 0.99999999999999989 ;
createNode transform -n "front_left_steer_DRV" -p "front_left_suspension_DRV";
	rename -uid "0B4B7B3B-48E0-CE6D-C8D4-398157B32B9B";
	setAttr ".r" -type "double3" 0 -38.282805007207259 0 ;
createNode transform -n "front_left_spin_DRV" -p "front_left_steer_DRV";
	rename -uid "418E7B33-41C1-72E4-9C30-32BC5DBE7779";
	setAttr ".r" -type "double3" 0 0 0 ;
createNode transform -n "front_left_wheel_CTRL" -p "front_left_spin_DRV";
	rename -uid "99990512-4F17-0412-E31C-4B8DF8611A86";
	addAttr -ci true -k true -sn "spin" -ln "spin" -at "double";
	addAttr -ci true -sn "autoSpin" -ln "autoSpin" -at "double";
	addAttr -ci true -k true -sn "steerOffset" -ln "steerOffset" -min -90 -max 90 -at "double";
	addAttr -ci true -sn "grounded" -ln "grounded" -min 0 -max 1 -at "bool";
	addAttr -ci true -sn "suspensionCompression" -ln "suspensionCompression" -at "double";
	addAttr -ci true -sn "tcRollInitialized" -ln "tcRollInitialized" -min 0 -max 1 -at "bool";
	addAttr -ci true -sn "tcPreviousWorldX" -ln "tcPreviousWorldX" -at "double";
	addAttr -ci true -sn "tcPreviousWorldY" -ln "tcPreviousWorldY" -at "double";
	addAttr -ci true -sn "tcPreviousWorldZ" -ln "tcPreviousWorldZ" -at "double";
	addAttr -ci true -sn "tcPreviousForwardX" -ln "tcPreviousForwardX" -at "double";
	addAttr -ci true -sn "tcPreviousForwardY" -ln "tcPreviousForwardY" -at "double";
	addAttr -ci true -sn "tcPreviousForwardZ" -ln "tcPreviousForwardZ" -at "double";
	addAttr -ci true -sn "tcLastEvaluationTime" -ln "tcLastEvaluationTime" -at "double";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".grounded" yes;
	setAttr ".suspensionCompression" -0.005770955405798475;
	setAttr ".tcRollInitialized" yes;
	setAttr ".tcPreviousWorldX" -80.107795747148486;
	setAttr ".tcPreviousWorldY" 30.256498835616654;
	setAttr ".tcPreviousWorldZ" -180.93922720465869;
	setAttr ".tcPreviousForwardX" -0.00093643387208928108;
	setAttr ".tcPreviousForwardY" -0.075619431607463469;
	setAttr ".tcPreviousForwardZ" 0.99713631197292563;
	setAttr ".tcLastEvaluationTime" 1;
	setAttr ".tcWheelId" -type "string" "front_left";
createNode nurbsCurve -n "front_left_wheel_CTRLShape" -p "front_left_wheel_CTRL";
	rename -uid "86208F92-459E-0983-A303-C18004C95F83";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 6;
	setAttr ".cc" -type "nurbsCurve" 
		3 16 2 no 3
		21 -2 -1 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18
		19
		8.8284603060805375e-16 34.808058324492706 -14.417969837878571
		5.4690819535088956e-31 37.675970837753646 -8.931688642499509e-15
		-8.8284603060805503e-16 34.808058324492706 14.417969837878593
		-1.6312867560752304e-15 26.640934467162214 26.640934467162218
		-2.1313788605812191e-15 14.417969837878589 34.808058324492713
		-2.3069878545612017e-15 -1.7379015688434388e-15 37.675970837753653
		-2.1313788605812183e-15 -14.417969837878591 34.808058324492698
		-1.6312867560752304e-15 -26.640934467162225 26.640934467162218
		-8.8284603060805474e-16 -34.808058324492713 14.417969837878587
		1.7433831420639737e-31 -37.675970837753646 -2.847160737737256e-15
		8.8284603060805553e-16 -34.808058324492706 -14.4179698378786
		1.6312867560752302e-15 -26.640934467162204 -26.640934467162214
		2.1313788605812194e-15 -14.417969837878582 -34.80805832449272
		2.3069878545612009e-15 6.4725436457779811e-15 -37.675970837753638
		2.1313788605812191e-15 14.417969837878603 -34.808058324492713
		1.6312867560752296e-15 26.640934467162221 -26.640934467162204
		8.8284603060805375e-16 34.808058324492706 -14.417969837878571
		5.4690819535088956e-31 37.675970837753646 -8.931688642499509e-15
		-8.8284603060805503e-16 34.808058324492706 14.417969837878593
		;
createNode transform -n "front_right_suspension_DRV" -p "vehicle_solver_GRP";
	rename -uid "B2ED03A4-4F4F-9056-854D-5B8D09452BEC";
createNode transform -n "front_right_steer_DRV" -p "front_right_suspension_DRV";
	rename -uid "AFAA5478-4427-BFBD-EFFD-36871AD93465";
	setAttr ".r" -type "double3" 0 -27.34583074315778 0 ;
createNode transform -n "front_right_spin_DRV" -p "front_right_steer_DRV";
	rename -uid "BF5F5056-4A72-7A5B-F5B9-62ADCA198D93";
	setAttr ".r" -type "double3" 0 0 0 ;
createNode transform -n "front_right_wheel_CTRL" -p "front_right_spin_DRV";
	rename -uid "08D19F6B-4967-3FC6-5FC4-8CA2C2A3EE4C";
	addAttr -ci true -k true -sn "spin" -ln "spin" -at "double";
	addAttr -ci true -sn "autoSpin" -ln "autoSpin" -at "double";
	addAttr -ci true -k true -sn "steerOffset" -ln "steerOffset" -min -90 -max 90 -at "double";
	addAttr -ci true -sn "grounded" -ln "grounded" -min 0 -max 1 -at "bool";
	addAttr -ci true -sn "suspensionCompression" -ln "suspensionCompression" -at "double";
	addAttr -ci true -sn "tcRollInitialized" -ln "tcRollInitialized" -min 0 -max 1 -at "bool";
	addAttr -ci true -sn "tcPreviousWorldX" -ln "tcPreviousWorldX" -at "double";
	addAttr -ci true -sn "tcPreviousWorldY" -ln "tcPreviousWorldY" -at "double";
	addAttr -ci true -sn "tcPreviousWorldZ" -ln "tcPreviousWorldZ" -at "double";
	addAttr -ci true -sn "tcPreviousForwardX" -ln "tcPreviousForwardX" -at "double";
	addAttr -ci true -sn "tcPreviousForwardY" -ln "tcPreviousForwardY" -at "double";
	addAttr -ci true -sn "tcPreviousForwardZ" -ln "tcPreviousForwardZ" -at "double";
	addAttr -ci true -sn "tcLastEvaluationTime" -ln "tcLastEvaluationTime" -at "double";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".grounded" yes;
	setAttr ".suspensionCompression" -0.029499145245667862;
	setAttr ".tcRollInitialized" yes;
	setAttr ".tcPreviousWorldX" 79.884106728875437;
	setAttr ".tcPreviousWorldY" 27.389978940520201;
	setAttr ".tcPreviousWorldZ" -181.00612805842627;
	setAttr ".tcPreviousForwardX" -0.00092571373958040483;
	setAttr ".tcPreviousForwardY" -0.075020315820130995;
	setAttr ".tcPreviousForwardZ" 0.99718157587689127;
	setAttr ".tcLastEvaluationTime" 1;
	setAttr ".tcWheelId" -type "string" "front_right";
createNode nurbsCurve -n "front_right_wheel_CTRLShape" -p "front_right_wheel_CTRL";
	rename -uid "0E79896F-484F-543D-545E-B38E5D54BEC4";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 13;
	setAttr ".cc" -type "nurbsCurve" 
		3 16 2 no 3
		21 -2 -1 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18
		19
		8.8284603060805375e-16 34.808058324492706 -14.417969837878571
		5.4690819535088956e-31 37.675970837753646 -8.931688642499509e-15
		-8.8284603060805503e-16 34.808058324492706 14.417969837878593
		-1.6312867560752304e-15 26.640934467162214 26.640934467162218
		-2.1313788605812191e-15 14.417969837878589 34.808058324492713
		-2.3069878545612017e-15 -1.7379015688434388e-15 37.675970837753653
		-2.1313788605812183e-15 -14.417969837878591 34.808058324492698
		-1.6312867560752304e-15 -26.640934467162225 26.640934467162218
		-8.8284603060805474e-16 -34.808058324492713 14.417969837878587
		1.7433831420639737e-31 -37.675970837753646 -2.847160737737256e-15
		8.8284603060805553e-16 -34.808058324492706 -14.4179698378786
		1.6312867560752302e-15 -26.640934467162204 -26.640934467162214
		2.1313788605812194e-15 -14.417969837878582 -34.80805832449272
		2.3069878545612009e-15 6.4725436457779811e-15 -37.675970837753638
		2.1313788605812191e-15 14.417969837878603 -34.808058324492713
		1.6312867560752296e-15 26.640934467162221 -26.640934467162204
		8.8284603060805375e-16 34.808058324492706 -14.417969837878571
		5.4690819535088956e-31 37.675970837753646 -8.931688642499509e-15
		-8.8284603060805503e-16 34.808058324492706 14.417969837878593
		;
createNode transform -n "rear_left_suspension_DRV" -p "vehicle_solver_GRP";
	rename -uid "67948757-4C97-C5AC-89BC-E7AC5184DD6A";
	setAttr ".s" -type "double3" 1 1 0.99999999999999989 ;
createNode transform -n "rear_left_steer_DRV" -p "rear_left_suspension_DRV";
	rename -uid "B92CB260-4D7D-7276-22DB-74BE3034344E";
	setAttr ".r" -type "double3" 0 0 0 ;
createNode transform -n "rear_left_spin_DRV" -p "rear_left_steer_DRV";
	rename -uid "1DE56736-4229-56C8-E60F-DB893F6481FA";
	setAttr ".r" -type "double3" 0 0 0 ;
createNode transform -n "rear_left_wheel_CTRL" -p "rear_left_spin_DRV";
	rename -uid "6E051A01-469A-864D-1DB0-44A637E1576F";
	addAttr -ci true -k true -sn "spin" -ln "spin" -at "double";
	addAttr -ci true -sn "autoSpin" -ln "autoSpin" -at "double";
	addAttr -ci true -k true -sn "steerOffset" -ln "steerOffset" -min -90 -max 90 -at "double";
	addAttr -ci true -sn "grounded" -ln "grounded" -min 0 -max 1 -at "bool";
	addAttr -ci true -sn "suspensionCompression" -ln "suspensionCompression" -at "double";
	addAttr -ci true -sn "tcRollInitialized" -ln "tcRollInitialized" -min 0 -max 1 -at "bool";
	addAttr -ci true -sn "tcPreviousWorldX" -ln "tcPreviousWorldX" -at "double";
	addAttr -ci true -sn "tcPreviousWorldY" -ln "tcPreviousWorldY" -at "double";
	addAttr -ci true -sn "tcPreviousWorldZ" -ln "tcPreviousWorldZ" -at "double";
	addAttr -ci true -sn "tcPreviousForwardX" -ln "tcPreviousForwardX" -at "double";
	addAttr -ci true -sn "tcPreviousForwardY" -ln "tcPreviousForwardY" -at "double";
	addAttr -ci true -sn "tcPreviousForwardZ" -ln "tcPreviousForwardZ" -at "double";
	addAttr -ci true -sn "tcLastEvaluationTime" -ln "tcLastEvaluationTime" -at "double";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".grounded" yes;
	setAttr ".suspensionCompression" 0.0080827310874064303;
	setAttr ".tcRollInitialized" yes;
	setAttr ".tcPreviousWorldX" -80.082594470914458;
	setAttr ".tcPreviousWorldY" 38.407999137892361;
	setAttr ".tcPreviousWorldZ" -420.80475547833998;
	setAttr ".tcPreviousForwardX" -0.0012971691064130491;
	setAttr ".tcPreviousForwardY" 0.096175994894604572;
	setAttr ".tcPreviousForwardZ" 0.99536349910891475;
	setAttr ".tcLastEvaluationTime" 1;
	setAttr ".tcWheelId" -type "string" "rear_left";
createNode nurbsCurve -n "rear_left_wheel_CTRLShape" -p "rear_left_wheel_CTRL";
	rename -uid "667705A3-4835-6D07-1A99-42858090EB89";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 6;
	setAttr ".cc" -type "nurbsCurve" 
		3 16 2 no 3
		21 -2 -1 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18
		19
		8.8284603060805375e-16 34.808058324492706 -14.417969837878571
		5.4690819535088956e-31 37.675970837753646 -8.931688642499509e-15
		-8.8284603060805503e-16 34.808058324492706 14.417969837878593
		-1.6312867560752304e-15 26.640934467162214 26.640934467162218
		-2.1313788605812191e-15 14.417969837878589 34.808058324492713
		-2.3069878545612017e-15 -1.7379015688434388e-15 37.675970837753653
		-2.1313788605812183e-15 -14.417969837878591 34.808058324492698
		-1.6312867560752304e-15 -26.640934467162225 26.640934467162218
		-8.8284603060805474e-16 -34.808058324492713 14.417969837878587
		1.7433831420639737e-31 -37.675970837753646 -2.847160737737256e-15
		8.8284603060805553e-16 -34.808058324492706 -14.4179698378786
		1.6312867560752302e-15 -26.640934467162204 -26.640934467162214
		2.1313788605812194e-15 -14.417969837878582 -34.80805832449272
		2.3069878545612009e-15 6.4725436457779811e-15 -37.675970837753638
		2.1313788605812191e-15 14.417969837878603 -34.808058324492713
		1.6312867560752296e-15 26.640934467162221 -26.640934467162204
		8.8284603060805375e-16 34.808058324492706 -14.417969837878571
		5.4690819535088956e-31 37.675970837753646 -8.931688642499509e-15
		-8.8284603060805503e-16 34.808058324492706 14.417969837878593
		;
createNode transform -n "rear_right_suspension_DRV" -p "vehicle_solver_GRP";
	rename -uid "D7A53204-4937-EF07-FEDB-D0A48D9AB296";
createNode transform -n "rear_right_steer_DRV" -p "rear_right_suspension_DRV";
	rename -uid "AB5078FA-412E-17D5-D389-7680D4259B0E";
	setAttr ".r" -type "double3" 0 0 0 ;
createNode transform -n "rear_right_spin_DRV" -p "rear_right_steer_DRV";
	rename -uid "79353D26-49D9-979E-3F4D-51B3118F68E6";
	setAttr ".r" -type "double3" 0 0 0 ;
createNode transform -n "rear_right_wheel_CTRL" -p "rear_right_spin_DRV";
	rename -uid "0DDB96D5-48FA-44B9-2A9D-378D449B5156";
	addAttr -ci true -k true -sn "spin" -ln "spin" -at "double";
	addAttr -ci true -sn "autoSpin" -ln "autoSpin" -at "double";
	addAttr -ci true -k true -sn "steerOffset" -ln "steerOffset" -min -90 -max 90 -at "double";
	addAttr -ci true -sn "grounded" -ln "grounded" -min 0 -max 1 -at "bool";
	addAttr -ci true -sn "suspensionCompression" -ln "suspensionCompression" -at "double";
	addAttr -ci true -sn "tcRollInitialized" -ln "tcRollInitialized" -min 0 -max 1 -at "bool";
	addAttr -ci true -sn "tcPreviousWorldX" -ln "tcPreviousWorldX" -at "double";
	addAttr -ci true -sn "tcPreviousWorldY" -ln "tcPreviousWorldY" -at "double";
	addAttr -ci true -sn "tcPreviousWorldZ" -ln "tcPreviousWorldZ" -at "double";
	addAttr -ci true -sn "tcPreviousForwardX" -ln "tcPreviousForwardX" -at "double";
	addAttr -ci true -sn "tcPreviousForwardY" -ln "tcPreviousForwardY" -at "double";
	addAttr -ci true -sn "tcPreviousForwardZ" -ln "tcPreviousForwardZ" -at "double";
	addAttr -ci true -sn "tcLastEvaluationTime" -ln "tcLastEvaluationTime" -at "double";
	addAttr -ci true -sn "tcWheelId" -ln "tcWheelId" -dt "string";
	setAttr ".grounded" yes;
	setAttr ".suspensionCompression" 0.026799274619660168;
	setAttr ".tcRollInitialized" yes;
	setAttr ".tcPreviousWorldX" 79.922424990428013;
	setAttr ".tcPreviousWorldY" 39.784244918474556;
	setAttr ".tcPreviousWorldZ" -420.75198479712344;
	setAttr ".tcPreviousForwardX" -0.0011388987414214927;
	setAttr ".tcPreviousForwardY" 0.079942349803807988;
	setAttr ".tcPreviousForwardZ" 0.99679883808996406;
	setAttr ".tcLastEvaluationTime" 1;
	setAttr ".tcWheelId" -type "string" "rear_right";
createNode nurbsCurve -n "rear_right_wheel_CTRLShape" -p "rear_right_wheel_CTRL";
	rename -uid "DC1EAA30-4C93-070D-92D2-8F85F25D1A1C";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 13;
	setAttr ".cc" -type "nurbsCurve" 
		3 16 2 no 3
		21 -2 -1 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18
		19
		8.8284603060805375e-16 34.808058324492706 -14.417969837878571
		5.4690819535088956e-31 37.675970837753646 -8.931688642499509e-15
		-8.8284603060805503e-16 34.808058324492706 14.417969837878593
		-1.6312867560752304e-15 26.640934467162214 26.640934467162218
		-2.1313788605812191e-15 14.417969837878589 34.808058324492713
		-2.3069878545612017e-15 -1.7379015688434388e-15 37.675970837753653
		-2.1313788605812183e-15 -14.417969837878591 34.808058324492698
		-1.6312867560752304e-15 -26.640934467162225 26.640934467162218
		-8.8284603060805474e-16 -34.808058324492713 14.417969837878587
		1.7433831420639737e-31 -37.675970837753646 -2.847160737737256e-15
		8.8284603060805553e-16 -34.808058324492706 -14.4179698378786
		1.6312867560752302e-15 -26.640934467162204 -26.640934467162214
		2.1313788605812194e-15 -14.417969837878582 -34.80805832449272
		2.3069878545612009e-15 6.4725436457779811e-15 -37.675970837753638
		2.1313788605812191e-15 14.417969837878603 -34.808058324492713
		1.6312867560752296e-15 26.640934467162221 -26.640934467162204
		8.8284603060805375e-16 34.808058324492706 -14.417969837878571
		5.4690819535088956e-31 37.675970837753646 -8.931688642499509e-15
		-8.8284603060805503e-16 34.808058324492706 14.417969837878593
		;
createNode transform -n "vehicle_ground_debug_GRP" -p "vehicle_RIG";
	rename -uid "6E96E9BF-4778-11BE-A761-E7809670C5EE";
createNode transform -n "front_left_groundRay_DBG" -p "vehicle_ground_debug_GRP";
	rename -uid "61BFEC38-41F5-3AC3-8AB3-05BD65E0595A";
createNode nurbsCurve -n "curveShape3" -p "front_left_groundRay_DBG";
	rename -uid "037FEA79-4308-E45C-E826-B89F29929EDE";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 14;
	setAttr ".cc" -type "nurbsCurve" 
		1 1 0 no 3
		2 0 1
		2
		-80.050385682316517 48.826120329608983 -180.41545208292621
		-80.212997436523438 -3.7719268798828125 -181.89903259277344
		;
createNode transform -n "front_right_groundRay_DBG" -p "vehicle_ground_debug_GRP";
	rename -uid "7E13F27D-408B-B023-3974-168280D0113F";
createNode nurbsCurve -n "curveShape4" -p "front_right_groundRay_DBG";
	rename -uid "151264F9-4E21-8BCE-F631-878D65761460";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 14;
	setAttr ".cc" -type "nurbsCurve" 
		1 1 0 no 3
		2 0 1
		2
		79.948849677979211 48.331464771978361 -180.41545208292621
		79.778907775878906 -6.6374797821044922 -181.96591186523438
		;
createNode transform -n "rear_left_groundRay_DBG" -p "vehicle_ground_debug_GRP";
	rename -uid "92B394F6-4486-B5AE-6AD2-19BEA021D94C";
createNode nurbsCurve -n "curveShape5" -p "rear_left_groundRay_DBG";
	rename -uid "C0B58BF1-4C53-7F91-A298-F0BBF1EAB74D";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 14;
	setAttr ".cc" -type "nurbsCurve" 
		1 1 0 no 3
		2 0 1
		2
		-80.029465705266205 55.592809352245766 -420.3200403717405
		-80.188491821289062 4.1536178588867188 -421.77093505859375
		;
createNode transform -n "rear_right_groundRay_DBG" -p "vehicle_ground_debug_GRP";
	rename -uid "C918D7FA-4802-062B-4708-16B21987ED3E";
createNode nurbsCurve -n "curveShape6" -p "rear_right_groundRay_DBG";
	rename -uid "AE257709-4321-97B5-08F5-7482365EA53E";
	setAttr -k off ".v";
	setAttr ".ove" yes;
	setAttr ".ovc" 14;
	setAttr ".cc" -type "nurbsCurve" 
		1 1 0 no 3
		2 0 1
		2
		79.969769655029523 55.098153794615143 -420.3200403717405
		79.816726684570312 5.5950746536254883 -421.71630859375
		;
createNode transform -n "vehicle_preview_geo_GRP" -p "vehicle_RIG";
	rename -uid "69FDB0AA-4485-854E-FC5B-DD85DF40A84D";
createNode transform -n "front_left_preview_GEO" -p "vehicle_preview_geo_GRP";
	rename -uid "52CC1F88-44DB-C5B8-7DD4-DB81B8A406DD";
createNode mesh -n "front_left_preview_GEOShape" -p "front_left_preview_GEO";
	rename -uid "B8CA1D6C-4643-F474-B72F-2B98FFF5BC6F";
	setAttr -k off ".v";
	setAttr ".vir" yes;
	setAttr ".vif" yes;
	setAttr ".uvst[0].uvsn" -type "string" "map1";
	setAttr ".cuvs" -type "string" "map1";
	setAttr ".dcc" -type "string" "Diffuse";
	setAttr ".covm[0]"  0 1 1;
	setAttr ".cdvm[0]"  0 1 1;
	setAttr ".ndt" 0;
createNode parentConstraint -n "front_left_preview_GEO_parentConstraint1" -p "front_left_preview_GEO";
	rename -uid "16515404-4092-5EAE-1314-7EAD03F2071E";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "front_left_wheel_JNTW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" -80 34.000000000000007 120 ;
	setAttr -k on ".w0";
createNode transform -n "front_right_preview_GEO" -p "vehicle_preview_geo_GRP";
	rename -uid "89B8059A-49B7-A283-CFA6-F9A1F9EBC46A";
createNode mesh -n "front_right_preview_GEOShape" -p "front_right_preview_GEO";
	rename -uid "D49AE733-4209-B410-67F4-CF84E1BE5CD9";
	setAttr -k off ".v";
	setAttr ".vir" yes;
	setAttr ".vif" yes;
	setAttr ".uvst[0].uvsn" -type "string" "map1";
	setAttr ".cuvs" -type "string" "map1";
	setAttr ".dcc" -type "string" "Diffuse";
	setAttr ".covm[0]"  0 1 1;
	setAttr ".cdvm[0]"  0 1 1;
	setAttr ".ndt" 0;
createNode parentConstraint -n "front_right_preview_GEO_parentConstraint1" -p "front_right_preview_GEO";
	rename -uid "4C1D1C1E-48C1-6D61-07BA-9088CE947E8E";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "front_right_wheel_JNTW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" 80 34.000000000000007 120 ;
	setAttr -k on ".w0";
createNode transform -n "rear_left_preview_GEO" -p "vehicle_preview_geo_GRP";
	rename -uid "F9FD7D94-4D21-C307-0998-D3BB22BB133B";
createNode mesh -n "rear_left_preview_GEOShape" -p "rear_left_preview_GEO";
	rename -uid "847D0ADD-44AB-23D2-62E6-A7B256ED7E90";
	setAttr -k off ".v";
	setAttr ".vir" yes;
	setAttr ".vif" yes;
	setAttr ".uvst[0].uvsn" -type "string" "map1";
	setAttr ".cuvs" -type "string" "map1";
	setAttr ".dcc" -type "string" "Diffuse";
	setAttr ".covm[0]"  0 1 1;
	setAttr ".cdvm[0]"  0 1 1;
	setAttr ".ndt" 0;
createNode parentConstraint -n "rear_left_preview_GEO_parentConstraint1" -p "rear_left_preview_GEO";
	rename -uid "F38B3B22-47A0-4A4D-D62C-09A133DEFBAB";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "rear_left_wheel_JNTW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" -80 34.000000000000007 -120 ;
	setAttr -k on ".w0";
createNode transform -n "rear_right_preview_GEO" -p "vehicle_preview_geo_GRP";
	rename -uid "363E90B8-4B12-5CCA-E3F2-8993C5CB9082";
createNode mesh -n "rear_right_preview_GEOShape" -p "rear_right_preview_GEO";
	rename -uid "61641F5C-46A0-B8EA-3289-738E906C5DFF";
	setAttr -k off ".v";
	setAttr ".vir" yes;
	setAttr ".vif" yes;
	setAttr ".uvst[0].uvsn" -type "string" "map1";
	setAttr ".cuvs" -type "string" "map1";
	setAttr ".dcc" -type "string" "Diffuse";
	setAttr ".covm[0]"  0 1 1;
	setAttr ".cdvm[0]"  0 1 1;
	setAttr ".ndt" 0;
createNode parentConstraint -n "rear_right_preview_GEO_parentConstraint1" -p "rear_right_preview_GEO";
	rename -uid "774D7B9E-430B-AD44-FD43-B09FB0420584";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "rear_right_wheel_JNTW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" 80 34.000000000000007 -120 ;
	setAttr -k on ".w0";
createNode transform -n "vehicle_chassis_preview_GEO" -p "vehicle_preview_geo_GRP";
	rename -uid "7A5D4049-4C67-09D9-1DF0-ECA13E6F71E9";
createNode mesh -n "vehicle_chassis_preview_GEOShape" -p "vehicle_chassis_preview_GEO";
	rename -uid "A03753F3-4F6D-6014-8327-BAACABBA79F0";
	setAttr -k off ".v";
	setAttr ".vir" yes;
	setAttr ".vif" yes;
	setAttr ".uvst[0].uvsn" -type "string" "map1";
	setAttr ".cuvs" -type "string" "map1";
	setAttr ".dcc" -type "string" "Diffuse";
	setAttr ".covm[0]"  0 1 1;
	setAttr ".cdvm[0]"  0 1 1;
	setAttr ".ndt" 0;
createNode parentConstraint -n "vehicle_chassis_preview_GEO_parentConstraint1" -p
		 "vehicle_chassis_preview_GEO";
	rename -uid "884A5902-40FD-6261-D6E8-4B916AE2EEDB";
	addAttr -dcb 0 -ci true -k true -sn "w0" -ln "vehicle_chassis_JNTW0" -dv 1 -min 
		0 -at "double";
	setAttr -k on ".nds";
	setAttr -k off ".v";
	setAttr -k off ".tx";
	setAttr -k off ".ty";
	setAttr -k off ".tz";
	setAttr -k off ".rx";
	setAttr -k off ".ry";
	setAttr -k off ".rz";
	setAttr -k off ".sx";
	setAttr -k off ".sy";
	setAttr -k off ".sz";
	setAttr ".erp" yes;
	setAttr ".rst" -type "double3" 0 65 0 ;
	setAttr -k on ".w0";
createNode transform -n "vehicle_demo_ground_GEO";
	rename -uid "57AF1B17-4D32-6146-3A24-5C98419FB90A";
createNode mesh -n "vehicle_demo_ground_GEOShape" -p "vehicle_demo_ground_GEO";
	rename -uid "C72A1BC2-4AAB-4A4A-180A-B8B90B8BD9F2";
	setAttr -k off ".v";
	setAttr ".vir" yes;
	setAttr ".vif" yes;
	setAttr ".uvst[0].uvsn" -type "string" "map1";
	setAttr ".cuvs" -type "string" "map1";
	setAttr ".dcc" -type "string" "Diffuse";
	setAttr ".covm[0]"  0 1 1;
	setAttr ".cdvm[0]"  0 1 1;
	setAttr -s 1225 ".pt";
	setAttr ".pt[0:165]" -type "float3"  0 11.401727 0 0 10.701017 0 0 10.000307 
		0 0 9.2995977 0 0 8.5988874 0 0 7.8981781 0 0 7.1974683 0 0 6.4967585 0 0 5.7960486 
		0 0 5.0953393 0 0 4.394629 0 0 3.6939194 0 0 2.9932098 0 0 2.2924998 0 0 1.5917896 
		0 0 0.8910805 0 0 0.19037041 0 0 -0.51033968 0 0 -1.2110488 0 0 -1.9117589 0 0 -2.612469 
		0 0 -3.3131781 0 0 -4.0138884 0 0 -4.7145982 0 0 -5.4153075 0 0 8.5368271 0 0 7.8957624 
		0 0 7.2546978 0 0 6.6136336 0 0 5.972569 0 0 5.3315043 0 0 4.6904402 0 0 4.0493755 
		0 0 3.4083111 0 0 2.767247 0 0 2.1261823 0 0 1.485118 0 0 0.84405375 0 0 0.20298898 
		0 0 -0.43807575 0 0 -1.0791396 0 0 -1.7202042 0 0 -2.361269 0 0 -3.0023329 0 0 -3.6433976 
		0 0 -4.2844625 0 0 -4.9255261 0 0 -5.5665908 0 0 -6.2076554 0 0 -6.8487191 0 0 5.3554435 
		0 0 4.7950063 0 0 4.2345681 0 0 3.6741304 0 0 3.1136925 0 0 2.5532548 0 0 1.9928173 
		0 0 1.4323792 0 0 0.87194163 0 0 0.31150404 0 0 -0.24893397 0 0 -0.80937159 0 0 -1.3698092 
		0 0 -1.9302472 0 0 -2.4906852 0 0 -3.0511224 0 0 -3.6115603 0 0 -4.1719985 0 0 -4.7324357 
		0 0 -5.2928734 0 0 -5.8533115 0 0 -6.4137487 0 0 -6.9741869 0 0 -7.5346246 0 0 -8.0950623 
		0 0 2.0589619 0 0 1.5974936 0 0 1.1360251 0 0 0.67455691 0 0 0.21308838 0 0 -0.24837983 
		0 0 -0.70984805 0 0 -1.1713166 0 0 -1.6327847 0 0 -2.0942531 0 0 -2.5557215 0 0 -3.0171897 
		0 0 -3.478658 0 0 -3.9401264 0 0 -4.4015951 0 0 -4.8630629 0 0 -5.3245316 0 0 -5.7859998 
		0 0 -6.247468 0 0 -6.7089362 0 0 -7.1704049 0 0 -7.6318727 0 0 -8.0933409 0 0 -8.5548096 
		0 0 -9.0162773 0 0 -1.1520675 0 0 -1.4994628 0 0 -1.8468585 0 0 -2.1942539 0 0 -2.5416496 
		0 0 -2.8890448 0 0 -3.2364402 0 0 -3.5838358 0 0 -3.9312313 0 0 -4.2786264 0 0 -4.6260223 
		0 0 -4.9734178 0 0 -5.3208127 0 0 -5.6682086 0 0 -6.015604 0 0 -6.3629994 0 0 -6.7103949 
		0 0 -7.0577903 0 0 -7.4051857 0 0 -7.7525811 0 0 -8.0999765 0 0 -8.4473724 0 0 -8.7947674 
		0 0 -9.1421633 0 0 -9.4895582 0 0 -4.0916123 0 0 -4.3135648 0 0 -4.5355177 0 0 -4.7574701 
		0 0 -4.979423 0 0 -5.2013755 0 0 -5.4233284 0 0 -5.6452808 0 0 -5.8672338 0 0 -6.0891862 
		0 0 -6.3111391 0 0 -6.5330915 0 0 -6.755044 0 0 -6.9769969 0 0 -7.1989498 0 0 -7.4209023 
		0 0 -7.6428547 0 0 -7.8648076 0 0 -8.0867596 0 0 -8.308713 0 0 -8.5306654 0 0 -8.7526178 
		0 0 -8.9745703 0 0 -9.1965237 0 0 -9.4184761 0 0 -6.6004457 0 0 -6.6896911 0 0 -6.7789369 
		0 0 -6.8681827 0 0 -6.9574285 0 0 -7.0466743 0 0 -7.13592 0 0 -7.2251658 0 0 -7.3144112 
		0 0 -7.403657 0 0 -7.4929028 0 0 -7.5821486 0 0 -7.6713943 0 0 -7.7606401 0 0 -7.8498859 
		0 0 -7.9391313 0;
	setAttr ".pt[166:331]" 0 -8.0283775 0 0 -8.1176233 0 0 -8.2068682 0 0 -8.296114 
		0 0 -8.3853598 0 0 -8.4746056 0 0 -8.5638514 0 0 -8.6530972 0 0 -8.7423429 0 0 -8.556201 
		0 0 -8.509819 0 0 -8.4634361 0 0 -8.4170542 0 0 -8.3706722 0 0 -8.3242893 0 0 -8.2779074 
		0 0 -8.2315245 0 0 -8.1851425 0 0 -8.1387606 0 0 -8.0923777 0 0 -8.0459957 0 0 -7.9996133 
		0 0 -7.9532309 0 0 -7.9068484 0 0 -7.8604665 0 0 -7.8140841 0 0 -7.7677016 0 0 -7.7213192 
		0 0 -7.6749368 0 0 -7.6285543 0 0 -7.5821724 0 0 -7.53579 0 0 -7.4894075 0 0 -7.4430251 
		0 0 -9.8804445 0 0 -9.6999521 0 0 -9.5194597 0 0 -9.3389673 0 0 -9.1584749 0 0 -8.9779825 
		0 0 -8.7974901 0 0 -8.6169977 0 0 -8.4365053 0 0 -8.2560129 0 0 -8.0755205 0 0 -7.8950286 
		0 0 -7.7145362 0 0 -7.5340438 0 0 -7.3535514 0 0 -7.1730595 0 0 -6.9925671 0 0 -6.8120747 
		0 0 -6.6315823 0 0 -6.4510899 0 0 -6.2705975 0 0 -6.0901055 0 0 -5.9096131 0 0 -5.7291207 
		0 0 -5.5486283 0 0 -10.542358 0 0 -10.233664 0 0 -9.9249687 0 0 -9.6162739 0 0 -9.307579 
		0 0 -8.9988842 0 0 -8.6901894 0 0 -8.3814945 0 0 -8.0727997 0 0 -7.7641053 0 0 -7.4554105 
		0 0 -7.1467156 0 0 -6.8380208 0 0 -6.529326 0 0 -6.2206311 0 0 -5.9119363 0 0 -5.6032414 
		0 0 -5.2945466 0 0 -4.9858522 0 0 -4.6771574 0 0 -4.3684621 0 0 -4.0597677 0 0 -3.7510729 
		0 0 -3.4423778 0 0 -3.1336834 0 0 -10.558792 0 0 -10.131998 0 0 -9.705204 0 0 -9.27841 
		0 0 -8.8516159 0 0 -8.4248219 0 0 -7.9980278 0 0 -7.5712333 0 0 -7.1444392 0 0 -6.7176452 
		0 0 -6.2908511 0 0 -5.8640571 0 0 -5.437263 0 0 -5.0104685 0 0 -4.583674 0 0 -4.1568804 
		0 0 -3.7300861 0 0 -3.3032918 0 0 -2.876498 0 0 -2.4497037 0 0 -2.0229094 0 0 -1.5961156 
		0 0 -1.1693213 0 0 -0.74252695 0 0 -0.31573325 0 0 -9.9907522 0 0 -9.4598274 0 0 
		-8.9289017 0 0 -8.3979769 0 0 -7.8670521 0 0 -7.3361273 0 0 -6.8052025 0 0 -6.2742777 
		0 0 -5.7433529 0 0 -5.2124281 0 0 -4.6815028 0 0 -4.150578 0 0 -3.6196532 0 0 -3.0887282 
		0 0 -2.5578029 0 0 -2.0268786 0 0 -1.4959534 0 0 -0.96502835 0 0 -0.43410397 0 0 
		0.096821189 0 0 0.62774634 0 0 1.1586707 0 0 1.6895958 0 0 2.220521 0 0 2.7514453 
		0 0 -8.9366894 0 0 -8.3190107 0 0 -7.7013321 0 0 -7.083653 0 0 -6.4659739 0 0 -5.8482952 
		0 0 -5.2306166 0 0 -4.6129375 0 0 -3.9952588 0 0 -3.3775802 0 0 -2.759901 0 0 -2.1422224 
		0 0 -1.5245438 0 0 -0.90686458 0 0 -0.28918543 0 0 0.32849279 0 0 0.94617194 0 0 
		1.5638511 0 0 2.1815293 0 0 2.7992084 0 0 3.4168875 0 0 4.0345659 0 0 4.652245 0 
		0 5.2699242 0 0 5.8876023 0 0 -7.5231533 0 0 -6.8389363 0 0 -6.1547194 0 0 -5.4705024 
		0 0 -4.7862854 0 0 -4.1020689 0 0 -3.4178519 0;
	setAttr ".pt[332:497]" 0 -2.7336349 0 0 -2.0494182 0 0 -1.3652015 0 0 -0.68098432 
		0 0 0.003232334 0 0 0.68744898 0 0 1.3716662 0 0 2.0558834 0 0 2.7400994 0 0 3.4243166 
		0 0 4.1085339 0 0 4.7927499 0 0 5.4769673 0 0 6.1611843 0 0 6.8454003 0 0 7.5296178 
		0 0 8.2138348 0 0 8.8980513 0 0 -5.8935943 0 0 -5.1652336 0 0 -4.436872 0 0 -3.7085114 
		0 0 -2.98015 0 0 -2.2517891 0 0 -1.5234283 0 0 -0.79506689 0 0 -0.066706017 0 0 0.66165483 
		0 0 1.3900162 0 0 2.1183772 0 0 2.8467379 0 0 3.5750995 0 0 4.3034606 0 0 5.0318213 
		0 0 5.7601824 0 0 6.488544 0 0 7.2169042 0 0 7.9452658 0 0 8.6736269 0 0 9.4019871 
		0 0 10.130349 0 0 10.85871 0 0 11.58707 0 0 -4.1962223 0 0 -3.4475558 0 0 -2.6988888 
		0 0 -1.9502224 0 0 -1.2015554 0 0 -0.45288897 0 0 0.29577747 0 0 1.0444444 0 0 1.7931108 
		0 0 2.5417774 0 0 3.2904444 0 0 4.0391107 0 0 4.7877769 0 0 5.5364442 0 0 6.285111 
		0 0 7.0337772 0 0 7.782444 0 0 8.5311108 0 0 9.2797766 0 0 10.028444 0 0 10.777111 
		0 0 11.525777 0 0 12.274444 0 0 13.02311 0 0 13.771776 0 0 -2.5718675 0 0 -1.8273987 
		0 0 -1.0829293 0 0 -0.33846033 0 0 0.40600908 0 0 1.150478 0 0 1.8949468 0 0 2.6394162 
		0 0 3.3838851 0 0 4.1283541 0 0 4.8728232 0 0 5.6172924 0 0 6.3617611 0 0 7.1062307 
		0 0 7.8506999 0 0 8.5951681 0 0 9.3396378 0 0 10.084107 0 0 10.828575 0 0 11.573045 
		0 0 12.317514 0 0 13.061982 0 0 13.806452 0 0 14.550921 0 0 15.29539 0 0 -1.1428518 
		0 0 -0.42694637 0 0 0.28895965 0 0 1.0048652 0 0 1.7207712 0 0 2.4366767 0 0 3.1525822 
		0 0 3.8684883 0 0 4.5843935 0 0 5.3002992 0 0 6.0162053 0 0 6.7321105 0 0 7.4480162 
		0 0 8.1639223 0 0 8.8798285 0 0 9.5957336 0 0 10.311639 0 0 11.027545 0 0 11.74345 
		0 0 12.459356 0 0 13.175262 0 0 13.891168 0 0 14.607073 0 0 15.322979 0 0 16.038885 
		0 0 -0.0036735535 0 0 0.66023773 0 0 1.3241495 0 0 1.9880607 0 0 2.6519725 0 0 3.3158839 
		0 0 3.979795 0 0 4.6437068 0 0 5.3076181 0 0 5.9715295 0 0 6.6354413 0 0 7.2993522 
		0 0 7.9632635 0 0 8.6271753 0 0 9.2910872 0 0 9.954998 0 0 10.61891 0 0 11.282822 
		0 0 11.946733 0 0 12.610644 0 0 13.274556 0 0 13.938467 0 0 14.602378 0 0 15.26629 
		0 0 15.930201 0 0 0.78574824 0 0 1.375936 0 0 1.9661242 0 0 2.5563121 0 0 3.1465001 
		0 0 3.7366879 0 0 4.3268757 0 0 4.9170637 0 0 5.5072517 0 0 6.0974393 0 0 6.6876278 
		0 0 7.2778153 0 0 7.8680029 0 0 8.4581909 0 0 9.0483799 0 0 9.638567 0 0 10.228755 
		0 0 10.818943 0 0 11.40913 0 0 11.999319 0 0 12.589507 0 0 13.179694 0 0 13.769882 
		0;
	setAttr ".pt[498:663]" 0 14.36007 0 0 14.950258 0 0 1.20376 0 0 1.7009079 
		0 0 2.1980562 0 0 2.6952043 0 0 3.1923525 0 0 3.6895003 0 0 4.1866484 0 0 4.6837964 
		0 0 5.1809444 0 0 5.6780925 0 0 6.175241 0 0 6.6723886 0 0 7.1695366 0 0 7.6666851 
		0 0 8.1638336 0 0 8.6609812 0 0 9.1581287 0 0 9.6552773 0 0 10.152425 0 0 10.649573 
		0 0 11.146722 0 0 11.643869 0 0 12.141017 0 0 12.638165 0 0 13.135313 0 0 1.2673689 
		0 0 1.655206 0 0 2.0430434 0 0 2.4308803 0 0 2.8187177 0 0 3.2065549 0 0 3.5943918 
		0 0 3.9822292 0 0 4.3700662 0 0 4.7579036 0 0 5.1457405 0 0 5.5335779 0 0 5.9214149 
		0 0 6.3092523 0 0 6.6970897 0 0 7.0849261 0 0 7.4727635 0 0 7.8606009 0 0 8.2484379 
		0 0 8.6362753 0 0 9.0241127 0 0 9.4119492 0 0 9.7997866 0 0 10.187624 0 0 10.57546 
		0 0 1.0293316 0 0 1.2951641 0 0 1.5609968 0 0 1.8268292 0 0 2.0926619 0 0 2.3584943 
		0 0 2.6243269 0 0 2.8901596 0 0 3.155992 0 0 3.4218245 0 0 3.6876571 0 0 3.9534898 
		0 0 4.2193222 0 0 4.4851546 0 0 4.7509875 0 0 5.01682 0 0 5.2826524 0 0 5.5484853 
		0 0 5.8143172 0 0 6.0801501 0 0 6.345983 0 0 6.611815 0 0 6.8776479 0 0 7.1434803 
		0 0 7.4093127 0 0 0.57222253 0 0 0.70734996 0 0 0.8424775 0 0 0.97760493 0 0 1.1127325 
		0 0 1.24786 0 0 1.3829874 0 0 1.5181149 0 0 1.6532423 0 0 1.7883698 0 0 1.9234973 
		0 0 2.0586247 0 0 2.1937523 0 0 2.3288798 0 0 2.4640074 0 0 2.5991347 0 0 2.7342622 
		0 0 2.8693898 0 0 3.0045171 0 0 3.1396446 0 0 3.2747722 0 0 3.4098995 0 0 3.545027 
		0 0 3.6801546 0 0 3.8152819 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 
		0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 
		0 0 0 0 0 0 0 0 0 -0.57222408 0 0 -0.70735192 0 0 -0.84247983 0 0 -0.97760767 0 0 
		-1.1127356 0 0 -1.2478634 0 0 -1.3829913 0 0 -1.5181192 0 0 -1.653247 0 0 -1.7883749 
		0 0 -1.9235028 0 0 -2.0586307 0 0 -2.1937585 0 0 -2.3288865 0 0 -2.4640143 0 0 -2.5991421 
		0 0 -2.7342701 0 0 -2.8693979 0 0 -3.0045257 0 0 -3.1396537 0 0 -3.2747815 0 0 -3.4099092 
		0 0 -3.5450373 0 0 -3.6801651 0 0 -3.8152928 0 0 -1.0293322 0 0 -1.2951648 0 0 -1.5609976 
		0 0 -1.8268303 0 0 -2.0926633 0 0 -2.358496 0 0 -2.6243286 0 0 -2.8901613 0 0 -3.1559942 
		0 0 -3.4218268 0 0 -3.6876595 0 0 -3.9534922 0 0 -4.2193251 0 0 -4.485158 0;
	setAttr ".pt[664:829]" 0 -4.7509909 0 0 -5.0168233 0 0 -5.2826562 0 0 -5.5484891 
		0 0 -5.8143215 0 0 -6.0801544 0 0 -6.3459868 0 0 -6.6118197 0 0 -6.8776522 0 0 -7.1434851 
		0 0 -7.409318 0 0 -1.2673689 0 0 -1.655206 0 0 -2.0430434 0 0 -2.4308803 0 0 -2.8187177 
		0 0 -3.2065549 0 0 -3.5943918 0 0 -3.9822292 0 0 -4.3700662 0 0 -4.7579036 0 0 -5.1457405 
		0 0 -5.5335779 0 0 -5.9214149 0 0 -6.3092523 0 0 -6.6970897 0 0 -7.0849261 0 0 -7.4727635 
		0 0 -7.8606009 0 0 -8.2484379 0 0 -8.6362753 0 0 -9.0241127 0 0 -9.4119492 0 0 -9.7997866 
		0 0 -10.187624 0 0 -10.57546 0 0 -1.2037593 0 0 -1.7009076 0 0 -2.1980562 0 0 -2.6952043 
		0 0 -3.192353 0 0 -3.6895013 0 0 -4.1866493 0 0 -4.6837978 0 0 -5.1809464 0 0 -5.6780944 
		0 0 -6.1752429 0 0 -6.6723914 0 0 -7.1695395 0 0 -7.666688 0 0 -8.1638365 0 0 -8.660985 
		0 0 -9.1581335 0 0 -9.655282 0 0 -10.15243 0 0 -10.649578 0 0 -11.146727 0 0 -11.643875 
		0 0 -12.141024 0 0 -12.638172 0 0 -13.13532 0 0 -0.78574735 0 0 -1.3759352 0 0 -1.9661236 
		0 0 -2.5563114 0 0 -3.1464999 0 0 -3.7366877 0 0 -4.3268757 0 0 -4.9170637 0 0 -5.5072517 
		0 0 -6.0974398 0 0 -6.6876278 0 0 -7.2778158 0 0 -7.8680038 0 0 -8.4581919 0 0 -9.0483799 
		0 0 -9.6385679 0 0 -10.228756 0 0 -10.818944 0 0 -11.409132 0 0 -11.99932 0 0 -12.589508 
		0 0 -13.179696 0 0 -13.769884 0 0 -14.360073 0 0 -14.95026 0 0 0.0036735535 0 0 -0.66023773 
		0 0 -1.3241495 0 0 -1.9880607 0 0 -2.6519725 0 0 -3.3158839 0 0 -3.979795 0 0 -4.6437068 
		0 0 -5.3076181 0 0 -5.9715295 0 0 -6.6354413 0 0 -7.2993522 0 0 -7.9632635 0 0 -8.6271753 
		0 0 -9.2910872 0 0 -9.954998 0 0 -10.61891 0 0 -11.282822 0 0 -11.946733 0 0 -12.610644 
		0 0 -13.274556 0 0 -13.938467 0 0 -14.602378 0 0 -15.26629 0 0 -15.930201 0 0 1.1428556 
		0 0 0.42695004 0 0 -0.28895611 0 0 -1.0048617 0 0 -1.7207679 0 0 -2.4366734 0 0 -3.1525791 
		0 0 -3.8684852 0 0 -4.5843906 0 0 -5.3002963 0 0 -6.0162024 0 0 -6.7321081 0 0 -7.4480138 
		0 0 -8.1639204 0 0 -8.8798265 0 0 -9.5957308 0 0 -10.311637 0 0 -11.027543 0 0 -11.743448 
		0 0 -12.459354 0 0 -13.175261 0 0 -13.891166 0 0 -14.607072 0 0 -15.322978 0 0 -16.038883 
		0 0 2.5718699 0 0 1.8274008 0 0 1.0829314 0 0 0.33846253 0 0 -0.40600693 0 0 -1.1504759 
		0 0 -1.8949447 0 0 -2.6394141 0 0 -3.383883 0 0 -4.1283517 0 0 -4.8728213 0 0 -5.61729 
		0 0 -6.3617592 0 0 -7.1062284 0 0 -7.850698 0 0 -8.5951662 0 0 -9.3396358 0 0 -10.084105 
		0 0 -10.828573 0 0 -11.573043 0 0 -12.317513 0 0 -13.061981 0 0 -13.80645 0 0 -14.55092 
		0 0 -15.295388 0 0 4.1962223 0 0 3.4475558 0 0 2.6988888 0 0 1.9502224 0 0 1.2015554 
		0;
	setAttr ".pt[830:995]" 0 0.45288897 0 0 -0.29577747 0 0 -1.0444444 0 0 -1.7931108 
		0 0 -2.5417774 0 0 -3.2904444 0 0 -4.0391107 0 0 -4.7877769 0 0 -5.5364442 0 0 -6.285111 
		0 0 -7.0337772 0 0 -7.782444 0 0 -8.5311108 0 0 -9.2797766 0 0 -10.028444 0 0 -10.777111 
		0 0 -11.525777 0 0 -12.274444 0 0 -13.02311 0 0 -13.771776 0 0 5.8935995 0 0 5.1652389 
		0 0 4.4368773 0 0 3.7085166 0 0 2.9801552 0 0 2.2517946 0 0 1.5234338 0 0 0.7950725 
		0 0 0.066711716 0 0 -0.66164905 0 0 -1.3900104 0 0 -2.118371 0 0 -2.8467319 0 0 -3.5750933 
		0 0 -4.3034544 0 0 -5.0318146 0 0 -5.7601762 0 0 -6.4885373 0 0 -7.2168975 0 0 -7.9452586 
		0 0 -8.6736202 0 0 -9.4019804 0 0 -10.130342 0 0 -10.858703 0 0 -11.587063 0 0 7.5231552 
		0 0 6.8389387 0 0 6.1547217 0 0 5.4705052 0 0 4.7862878 0 0 4.1020713 0 0 3.4178548 
		0 0 2.7336378 0 0 2.0494211 0 0 1.3652045 0 0 0.68098742 0 0 -0.0032291724 0 0 -0.68744576 
		0 0 -1.3716629 0 0 -2.0558798 0 0 -2.7400961 0 0 -3.4243131 0 0 -4.10853 0 0 -4.7927465 
		0 0 -5.4769635 0 0 -6.1611805 0 0 -6.8453965 0 0 -7.5296135 0 0 -8.2138309 0 0 -8.8980465 
		0 0 8.9366894 0 0 8.3190107 0 0 7.7013321 0 0 7.083653 0 0 6.4659739 0 0 5.8482952 
		0 0 5.2306166 0 0 4.6129375 0 0 3.9952588 0 0 3.3775802 0 0 2.759901 0 0 2.1422224 
		0 0 1.5245438 0 0 0.90686458 0 0 0.28918543 0 0 -0.32849279 0 0 -0.94617194 0 0 -1.5638511 
		0 0 -2.1815293 0 0 -2.7992084 0 0 -3.4168875 0 0 -4.0345659 0 0 -4.652245 0 0 -5.2699242 
		0 0 -5.8876023 0 0 9.9907541 0 0 9.4598303 0 0 8.9289055 0 0 8.3979807 0 0 7.8670559 
		0 0 7.3361311 0 0 6.8052068 0 0 6.274282 0 0 5.7433572 0 0 5.2124329 0 0 4.6815081 
		0 0 4.1505837 0 0 3.6196592 0 0 3.0887341 0 0 2.5578094 0 0 2.0268853 0 0 1.4959605 
		0 0 0.96503556 0 0 0.43411145 0 0 -0.096813411 0 0 -0.6277383 0 0 -1.1586623 0 0 
		-1.6895872 0 0 -2.2205122 0 0 -2.7514362 0 0 10.558793 0 0 10.131999 0 0 9.705205 
		0 0 9.2784109 0 0 8.8516169 0 0 8.4248228 0 0 7.9980292 0 0 7.5712347 0 0 7.1444411 
		0 0 6.7176471 0 0 6.290853 0 0 5.864059 0 0 5.4372654 0 0 5.0104709 0 0 4.5836768 
		0 0 4.1568832 0 0 3.7300892 0 0 3.3032949 0 0 2.8765013 0 0 2.4497073 0 0 2.022913 
		0 0 1.5961195 0 0 1.1693254 0 0 0.74253112 0 0 0.31573761 0 0 10.542358 0 0 10.233664 
		0 0 9.9249687 0 0 9.6162739 0 0 9.307579 0 0 8.9988842 0 0 8.6901894 0 0 8.3814945 
		0 0 8.0727997 0 0 7.7641053 0 0 7.4554105 0 0 7.1467156 0 0 6.8380208 0 0 6.529326 
		0 0 6.2206311 0 0 5.9119363 0 0 5.6032414 0 0 5.2945466 0 0 4.9858522 0 0 4.6771574 
		0 0 4.3684621 0;
	setAttr ".pt[996:1161]" 0 4.0597677 0 0 3.7510729 0 0 3.4423778 0 0 3.1336834 
		0 0 9.8804417 0 0 9.6999493 0 0 9.5194578 0 0 9.3389654 0 0 9.158474 0 0 8.9779816 
		0 0 8.7974901 0 0 8.6169977 0 0 8.4365063 0 0 8.2560139 0 0 8.0755215 0 0 7.89503 
		0 0 7.7145381 0 0 7.5340462 0 0 7.3535542 0 0 7.1730623 0 0 6.9925704 0 0 6.812078 
		0 0 6.6315866 0 0 6.4510946 0 0 6.2706022 0 0 6.0901108 0 0 5.9096184 0 0 5.7291265 
		0 0 5.548635 0 0 8.5561991 0 0 8.5098171 0 0 8.4634342 0 0 8.4170523 0 0 8.3706703 
		0 0 8.3242884 0 0 8.2779064 0 0 8.2315235 0 0 8.1851416 0 0 8.1387596 0 0 8.0923777 
		0 0 8.0459957 0 0 7.9996133 0 0 7.9532309 0 0 7.9068489 0 0 7.860467 0 0 7.8140845 
		0 0 7.7677026 0 0 7.7213206 0 0 7.6749382 0 0 7.6285563 0 0 7.5821738 0 0 7.5357919 
		0 0 7.4894099 0 0 7.4430275 0 0 6.6004457 0 0 6.6896911 0 0 6.7789369 0 0 6.8681827 
		0 0 6.9574285 0 0 7.0466743 0 0 7.13592 0 0 7.2251658 0 0 7.3144112 0 0 7.403657 
		0 0 7.4929028 0 0 7.5821486 0 0 7.6713943 0 0 7.7606401 0 0 7.8498859 0 0 7.9391313 
		0 0 8.0283775 0 0 8.1176233 0 0 8.2068682 0 0 8.296114 0 0 8.3853598 0 0 8.4746056 
		0 0 8.5638514 0 0 8.6530972 0 0 8.7423429 0 0 4.0916042 0 0 4.3135571 0 0 4.5355105 
		0 0 4.7574635 0 0 4.9794164 0 0 5.2013698 0 0 5.4233227 0 0 5.6452756 0 0 5.8672285 
		0 0 6.0891814 0 0 6.3111348 0 0 6.5330877 0 0 6.7550406 0 0 6.9769936 0 0 7.198947 
		0 0 7.4208999 0 0 7.6428528 0 0 7.8648062 0 0 8.0867586 0 0 8.308712 0 0 8.5306654 
		0 0 8.7526178 0 0 8.9745712 0 0 9.1965237 0 0 9.4184771 0 0 1.152063 0 0 1.4994586 
		0 0 1.8468543 0 0 2.1942499 0 0 2.5416458 0 0 2.8890412 0 0 3.2364368 0 0 3.5838325 
		0 0 3.9312282 0 0 4.2786236 0 0 4.6260195 0 0 4.9734149 0 0 5.3208103 0 0 5.6682062 
		0 0 6.0156021 0 0 6.3629975 0 0 6.710393 0 0 7.0577888 0 0 7.4051843 0 0 7.7525802 
		0 0 8.0999756 0 0 8.4473715 0 0 8.7947674 0 0 9.1421623 0 0 9.4895582 0 0 -2.0589619 
		0 0 -1.5974936 0 0 -1.1360251 0 0 -0.67455691 0 0 -0.21308838 0 0 0.24837983 0 0 
		0.70984805 0 0 1.1713166 0 0 1.6327847 0 0 2.0942531 0 0 2.5557215 0 0 3.0171897 
		0 0 3.478658 0 0 3.9401264 0 0 4.4015951 0 0 4.8630629 0 0 5.3245316 0 0 5.7859998 
		0 0 6.247468 0 0 6.7089362 0 0 7.1704049 0 0 7.6318727 0 0 8.0933409 0 0 8.5548096 
		0 0 9.0162773 0 0 -5.3554482 0 0 -4.7950106 0 0 -4.2345724 0 0 -3.6741347 0 0 -3.1136966 
		0 0 -2.5532589 0 0 -1.9928212 0 0 -1.4323831 0 0 -0.87194538 0 0 -0.31150764 0 0 
		0.2489305 0 0 0.80936825 0;
	setAttr ".pt[1162:1224]" 0 1.3698059 0 0 1.9302441 0 0 2.4906821 0 0 3.0511196 
		0 0 3.6115577 0 0 4.1719956 0 0 4.7324333 0 0 5.2928715 0 0 5.8533096 0 0 6.4137468 
		0 0 6.974185 0 0 7.5346231 0 0 8.0950603 0 0 -8.5368309 0 0 -7.8957667 0 0 -7.2547021 
		0 0 -6.6136374 0 0 -5.9725728 0 0 -5.3315086 0 0 -4.690444 0 0 -4.0493793 0 0 -3.4083149 
		0 0 -2.7672505 0 0 -2.1261857 0 0 -1.4851214 0 0 -0.84405696 0 0 -0.20299211 0 0 
		0.43807271 0 0 1.0791366 0 0 1.7202015 0 0 2.3612664 0 0 3.0023303 0 0 3.6433949 
		0 0 4.2844601 0 0 4.9255238 0 0 5.5665884 0 0 6.2076535 0 0 6.8487172 0 0 -11.401727 
		0 0 -10.701017 0 0 -10.000307 0 0 -9.2995977 0 0 -8.5988874 0 0 -7.8981781 0 0 -7.1974683 
		0 0 -6.4967585 0 0 -5.7960486 0 0 -5.0953393 0 0 -4.394629 0 0 -3.6939194 0 0 -2.9932098 
		0 0 -2.2924998 0 0 -1.5917896 0 0 -0.8910805 0 0 -0.19037041 0 0 0.51033968 0 0 1.2110488 
		0 0 1.9117589 0 0 2.612469 0 0 3.3131781 0 0 4.0138884 0 0 4.7145982 0 0 5.4153075 
		0;
	setAttr ".ndt" 0;
createNode lightLinker -s -n "lightLinker1";
	rename -uid "BB70F4F0-404B-AC90-F8F5-89BFA690C409";
	setAttr -s 2 ".lnk";
	setAttr -s 2 ".slnk";
createNode displayLayerManager -n "layerManager";
	rename -uid "855DF1F0-4B02-1834-BBEC-4C904D3A62A9";
createNode displayLayer -n "defaultLayer";
	rename -uid "2D92E38C-4ED1-1182-609B-5683DF20CC90";
	setAttr ".ufem" -type "stringArray" 0  ;
createNode renderLayerManager -n "renderLayerManager";
	rename -uid "FF02D4B5-41FC-6E42-90BC-51A6B34D966A";
createNode renderLayer -n "defaultRenderLayer";
	rename -uid "E5EA16B7-4246-7BCC-F173-24B88729D6A2";
	setAttr ".g" yes;
createNode script -n "uiConfigurationScriptNode";
	rename -uid "C32C35A1-4D0F-1E08-362A-738B06B78CCD";
	setAttr ".b" -type "string" "// Maya Mel UI Configuration File.\n// No UI generated in batch mode.\n";
	setAttr ".st" 3;
createNode script -n "sceneConfigurationScriptNode";
	rename -uid "F7C96C68-459A-87D7-AFC1-ED9BD095EE3F";
	setAttr ".b" -type "string" "playbackOptions -min 1 -max 80 -ast 1 -aet 200 ";
	setAttr ".st" 6;
createNode polyCylinder -n "polyCylinder1";
	rename -uid "F688668E-4AAF-4621-AFFE-B2AA4721852C";
	setAttr ".ax" -type "double3" 1 0 0 ;
	setAttr ".r" 34;
	setAttr ".h" 22.1;
	setAttr ".sa" 24;
	setAttr ".sc" 1;
createNode polyCylinder -n "polyCylinder2";
	rename -uid "E4938C94-4761-1838-EEE2-968FEB1EB0EE";
	setAttr ".ax" -type "double3" 1 0 0 ;
	setAttr ".r" 34;
	setAttr ".h" 22.1;
	setAttr ".sa" 24;
	setAttr ".sc" 1;
createNode polyCylinder -n "polyCylinder3";
	rename -uid "19CBAFB4-4687-A6C6-FAC3-D483505B5286";
	setAttr ".ax" -type "double3" 1 0 0 ;
	setAttr ".r" 34;
	setAttr ".h" 22.1;
	setAttr ".sa" 24;
	setAttr ".sc" 1;
createNode polyCylinder -n "polyCylinder4";
	rename -uid "08CE6BC7-48CF-1D63-5E1B-6BB8B5228083";
	setAttr ".ax" -type "double3" 1 0 0 ;
	setAttr ".r" 34;
	setAttr ".h" 22.1;
	setAttr ".sa" 24;
	setAttr ".sc" 1;
createNode polyCube -n "polyCube1";
	rename -uid "E7C0A98D-4433-4356-66CC-88B821199D22";
	setAttr ".w" 176;
	setAttr ".h" 50;
	setAttr ".d" 300;
createNode polyPlane -n "polyPlane1";
	rename -uid "E1402215-4148-ED05-F8F0-388F8B5CD046";
	setAttr ".w" 1000;
	setAttr ".h" 1000;
	setAttr ".sw" 24;
	setAttr ".sh" 48;
createNode animCurveTL -n "vehicle_global_CTRL_translateX";
	rename -uid "2097E525-4E24-4F33-C056-9B85DEE3FDB5";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 3 ".ktv[0:2]"  1 0 40 60 80 0;
createNode animCurveTL -n "vehicle_global_CTRL_translateZ";
	rename -uid "D08371D3-4F1E-748C-A29B-ECB6A5CFD037";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 3 ".ktv[0:2]"  1 -300 40 0 80 300;
createNode animCurveTA -n "vehicle_global_CTRL_rotateY";
	rename -uid "C1F93F5D-4E57-F153-9ECB-9CA13EA7798D";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 3 ".ktv[0:2]"  1 0 40 12.000000000000002 80 0;
createNode animCurveTU -n "vehicle_chassis_CTRL_steering";
	rename -uid "4DBCB950-4873-5C5C-14BA-CD9A015D543A";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 3 ".ktv[0:2]"  1 0 40 0 80 0;
createNode animCurveTL -n "front_left_suspension_DRV_translateX";
	rename -uid "6ACBDC8D-4754-C3DB-F5A8-799A04442AD8";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -80.107795747148486 2 -80.108473989263175
		 3 -80.11048025851116 4 -80.11259454766234 5 -80.116877480691926 6 -80.123189473501284
		 7 -80.130864661869381 8 -80.138863028001524 9 -80.146837606608159 10 -80.153941222500904
		 11 -80.164699868040273 12 -80.173904119698051 13 -80.180428655203499 14 -80.190495346265351
		 15 -80.198238832427592 16 -80.202653000549162 17 -80.208505125192687 18 -80.209491619691235
		 19 -80.212424095891478 20 -80.20960291907474 21 -80.206732222312098 22 -80.202604310305077
		 23 -80.195672159566541 24 -80.187193284490576 25 -80.176193580632258 26 -80.165567393175522
		 27 -80.152207696029194 28 -80.14045743052948 29 -80.126109048859647 30 -80.11413528124875
		 31 -80.099843697272235 32 -80.088820375516462 33 -80.075342089344574 34 -80.064303649361946
		 35 -80.052117950503444 36 -80.041065776556906 37 -80.030359234080919 38 -80.01880103700627
		 39 -80.010045148892317 40 -79.999837279416042 41 -79.990399031229344 42 -79.980138164318447
		 43 -79.968561868328834 44 -79.957568547085657 45 -79.944957910312155 46 -79.931767081469118
		 47 -79.918479043279746 48 -79.903341638723234 49 -79.889556984352552 50 -79.873228464605759
		 51 -79.859220596791928 52 -79.843292373373203 53 -79.829983616208523 54 -79.816718049541763
		 55 -79.803954429078047 56 -79.794644142291673 57 -79.784598199872136 58 -79.78057866272259
		 59 -79.774562060933903 60 -79.774494987411344 61 -79.773014182837031 62 -79.776578764155261
		 63 -79.779596881012466 64 -79.785063724833279 65 -79.794073094408219 66 -79.801773989609586
		 67 -79.811974158103453 68 -79.82137058251682 69 -79.8313011942721 70 -79.841403973706136
		 71 -79.851622784439257 72 -79.860356155551685 73 -79.868426696198526 74 -79.875562615617227
		 75 -79.882838410038687 76 -79.888826514966581 77 -79.893253597167188 78 -79.89576109348765
		 79 -79.897916756077265 80 -79.898571099677852;
createNode animCurveTL -n "front_left_suspension_DRV_translateY";
	rename -uid "3F223D0D-4022-E478-9D8C-ED869FE119BE";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 30.256498835616654 2 30.227232664299613
		 3 30.140963590405427 4 29.999585008504987 5 29.805865454325811 6 29.562035545372964
		 7 29.27035653877936 8 28.952471004616768 9 28.676868944318585 10 28.370829529461638
		 11 28.036999871890067 12 27.786744681372106 13 27.577169025658549 14 27.354837611652634
		 15 27.308336176224223 16 27.287621629421444 17 27.374980656755525 18 27.595438297961586
		 19 27.823218901122068 20 28.353412116140767 21 28.835794894860662 22 29.569339746462006
		 23 30.277580121325215 24 31.173809108929213 25 32.050004146957612 26 33.032052999483859
		 27 33.995321921980569 28 34.968021246953249 29 35.926292523602022 30 36.797968550660499
		 31 37.660840974292647 32 38.363812368259815 33 39.054729552616536 34 39.55916254178986
		 35 40.025198929277344 36 40.342947393610459 37 40.5611290454111 38 40.73922193396978
		 39 40.718838678050084 40 40.699461710284055 41 40.592825149889229 42 40.352303111523888
		 43 40.152563542007563 44 39.678155043789282 45 39.190123869523397 46 38.624899741877904
		 47 37.919511114685335 48 37.194903614769288 49 36.322057936285375 50 35.450219567490727
		 51 34.481750684081931 52 33.509137700176183 53 32.525872865805212 54 31.546808359503189
		 55 30.60656034801282 56 29.70806963397785 57 28.877192488872907 58 28.137300444646108
		 59 27.469709744703422 60 26.948821301483626 61 26.474033536762121 62 26.207395540365489
		 63 25.947673165405391 64 25.916833447869486 65 25.910160788052906 66 26.019851835780329
		 67 26.237179655274588 68 26.443886411378251 69 26.795844128569058 70 27.156009508946113
		 71 27.490205005693134 72 27.885653380658326 73 28.270289167149329 74 28.619123028831638
		 75 28.92129448286029 76 29.173608726812596 77 29.374233106795828 78 29.520248976283924
		 79 29.698181161894986 80 29.733303820901362;
createNode animCurveTL -n "front_left_suspension_DRV_translateZ";
	rename -uid "28CD3DE5-4259-3C41-61BD-7BAFB23E4411";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -180.93922720465869 2 -180.55373565341259
		 3 -179.41745562771339 4 -177.55555271676218 5 -175.00400786407863 6 -171.79219061932119
		 7 -167.95018448902039 8 -163.50348284819427 9 -158.47848846527353 10 -152.89924745858707
		 11 -146.81239106958569 12 -140.22200438254518 13 -133.16627547444827 14 -125.67993834097581
		 15 -117.77347448234399 16 -109.48602405701622 17 -100.84108503041527 18 -91.873805898555489
		 19 -82.607067291855529 20 -73.076620642787432 21 -63.308220815105358 22 -53.338759042205218
		 23 -43.212455577703089 24 -32.943391465536003 25 -22.589183158414265 26 -12.168734538186555
		 27 -1.7288133842697064 28 8.7011529841368844 29 19.086420816028852 30 29.389169173697471
		 31 39.584463626940476 32 49.629450606406728 33 59.505628386519362 34 69.169015815111393
		 35 78.602458542594988 36 87.763048656607907 37 96.63387753337858 38 105.17281573867552
		 39 113.35631205478862 40 121.15503272971715 41 128.92564374531111 42 137.02492681099744
		 43 145.41286099359377 44 154.07970395269615 45 162.97732677818587 46 172.09164154959373
		 47 181.38197207223138 48 190.83138480733132 49 200.40162661966335 50 210.07494804112019
		 51 219.81763406075848 52 229.60836139029666 53 239.42147025250082 54 249.23165864983036
		 55 259.01531504774107 56 268.7536302315176 57 278.41471911755104 58 287.98845619705185
		 59 297.43452748438756 60 306.74729636925218 61 315.88172871695707 62 324.83190741804276
		 63 333.55124059181486 64 342.0286614298322 65 350.22842441098163 66 358.11999949407488
		 67 365.67029070896899 68 372.84958068868292 69 379.63835339203382 70 385.98428648378581
		 71 391.87163832230851 72 397.2712623856653 73 402.14250542140229 74 406.45263375091156
		 75 410.18577233737869 76 413.3029308465226 77 415.781319838456 78 417.58532010387091
		 79 418.69104278686353 80 419.06516507123581;
createNode animCurveTA -n "front_left_suspension_DRV_rotateX";
	rename -uid "A09F9DB9-4835-5BBD-B012-2CBBB8BA7153";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 4.3370815958969615 2 4.3370815996963259
		 3 4.3370816109417989 4 4.3370816268830525 5 4.3370816488048671 6 4.3370816755610662
		 7 4.3370817075007109 8 3.1017390893021854 9 3.1017391131658756 10 3.1017391335431674
		 11 3.1017391528534297 12 1.6308656085425248 13 1.6308656129937282 14 1.6308656122948373
		 15 0.042142585583672988 16 0.042142585456146422 17 -1.5366004634631554 18 -1.536600457709854
		 19 -1.536600448529436 20 -2.9787884309291104 21 -2.9787884223318191 22 -4.1702753744224728
		 23 -4.1702753726143413 24 -5.0185837573773364 25 -5.0185837570663434 26 -5.4592272996527242
		 27 -5.4592272976130749 28 -5.4592281488648613 29 -5.4592281560679803 30 -5.0185856284804506
		 31 -5.0185856584032082 32 -4.1702755284426996 33 -4.1702755744240889 34 -2.9787893746680689
		 35 -2.9787894109940205 36 -1.5366044616279024 37 -1.5366044728192534 38 0.042140517649449774
		 39 0.042140517490675204 40 0.04214051709884916 41 1.6308625960448364 42 1.6308625644693477
		 43 3.1017357688348133 44 3.1017356781141538 45 3.1017355727548215 46 4.3370824717699596
		 47 4.3370823251161426 48 5.2390047158374529 49 5.2390045847672617 50 5.7362903807552588
		 51 5.736290312104547 52 5.7884422122039911 53 5.7884422049798685 54 5.7884422178697994
		 55 5.3876354889843032 56 5.3876355148032307 57 4.5592639442015379 58 4.5592639594386766
		 59 3.3611719717918378 60 3.3611719755605036 61 1.8810110020701831 62 1.8810110020743489
		 63 1.8810110021261439 64 0.23077470477159276 65 0.23077470453509769 66 -1.4618559709616019
		 67 -1.4618559667573321 68 -1.4618559623748126 69 -3.0646553979949074 70 -3.0646553795434741
		 71 -3.0646553600312041 72 -4.4528148844673829 73 -4.4528148461510897 74 -4.4528148160331629
		 75 -4.4528147859196103 76 -4.4528147627220198 77 -4.4528147437480845 78 -4.452814731823084
		 79 -5.5194738842594617 80 -5.5194738793197029;
createNode animCurveTA -n "front_left_suspension_DRV_rotateY";
	rename -uid "1B81AB81-4DD8-2D89-67F3-B89D3D63DBEB";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0.023904831836390666 2 0.024024603960876339
		 3 0.024375660464009963 4 0.024864816298389991 5 0.025522179041905377 6 0.026302254947345775
		 7 0.027204181326005116 8 0.027385071878869027 9 0.02829145309655514 10 0.029043034333969802
		 11 0.029737735961013163 12 0.027916680396938384 13 0.02823572310915554 14 0.028185868672880955
		 15 0.024175472199976896 16 0.023761006515744944 17 0.018108778647188691 18 0.017416973285558919
		 19 0.016252203406936262 20 0.010185537278544817 21 0.009209384807456672 22 0.0035409599164474281
		 23 0.003113958073746855 24 -0.00074992673770878592 25 -0.00039569101560101293 26 -0.0016174588176371613
		 27 -0.00041301844054535841 28 0.0013132709126290811 29 0.0032189092334646177 30 0.0075661823371658346
		 31 0.0098129344416924263 32 0.015950097048964929 33 0.018074015846856379 34 0.024827219065351281
		 35 0.026389116080044826 36 0.032622304663734024 37 0.03334699033858151 38 0.038175909834947799
		 39 0.037850529328466165 40 0.037035320628596324 41 0.039664120830408628 42 0.038028391564726052
		 43 0.038041767522302462 44 0.035430641790856331 45 0.032132981148488025 46 0.029437145887024525
		 47 0.025396074005028298 48 0.020954281006926059 49 0.016591578299157791 50 0.011502139977219217
		 51 0.0073475210861695135 52 0.0029109394628642491 53 -0.00055444780402172638 54 -0.0038572273464497551
		 55 -0.0056597583905097495 56 -0.0079626734604676917 57 -0.0071122934430420861 58 -0.0085135641349778478
		 59 -0.0049656166103091174 60 -0.0056577819138342459 61 0.00012464762535276366 62 -0.00017342203500150791
		 63 -0.00045912802730217392 64 0.0068464904822694572 65 0.0063360958298588838 66 0.013849885577353293
		 67 0.013150697708749865 68 0.012379902180290716 69 0.018992003008842864 70 0.01792216977210246
		 71 0.0167165075992914 72 0.021997429875831743 73 0.020676166888726581 74 0.019575108342159097
		 75 0.018408484097047217 76 0.017456708096819248 77 0.01663779453279839 78 0.016101812725625865
		 79 0.020418349925957542 80 0.020274397210911434;
createNode animCurveTA -n "front_left_suspension_DRV_rotateZ";
	rename -uid "485AA7CD-4D7A-8C47-F5EE-B09CFFEEDE11";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -1.0246789038619997 2 -1.0246698201918418
		 3 -1.0246431956203399 4 -1.0246060974197557 5 -1.0245562421928223 6 -1.0244970802428786
		 7 -1.0244286769969666 8 -1.002494017555609 9 -1.0024449021055708 10 -1.0024041750356332
		 11 -1.0023665301867404 12 -0.94781051170962305 13 -0.94780142803156198 14 -0.94780284747050458
		 15 -0.86217226664461244 16 -0.86217257149534288 17 -0.74804087689116283 18 -0.74802231909458539
		 19 -0.74799107394464259 20 -0.60897873237509137 21 -0.60892793675982337 22 -0.44967969569436556
		 23 -0.4496485613506625 24 -0.27561236296477498 25 -0.27564347035296727 26 -0.092752460960679239
		 27 -0.092867570389343596 28 0.092781177321272501 29 0.09259905375818743 30 0.27501339834829513
		 31 0.27481609860486333 32 0.44825831387154152 33 0.44810345078462049 34 0.60715655576495797
		 35 0.60707527998605748 36 0.74667914197556051 37 0.74665970210598465 38 0.86221817384569532
		 39 0.86221793453123696 40 0.86221733495252217 41 0.94973449043841429 42 0.94968791857991175
		 43 1.006037961674904 44 1.00589646879731 45 1.0057177736627207 46 1.0287269498071299
		 47 1.0284204697141666 48 1.0173441433630204 49 1.0169441115567293 50 0.97227730647542354
		 51 0.97185996251239537 52 0.89533676779543248 53 0.89498547283452468 54 0.8946506618243566
		 55 0.78913744588914314 56 0.78892025772298824 57 0.65788392354182579 58 0.6577721826429378
		 59 0.50538024416412752 60 0.50533959266894213 61 0.33634117643077466 62 0.33633138733578949
		 63 0.33632200428387715 64 0.15601409064337526 65 0.15601203487567475 66 -0.029824726768493199
		 67 -0.029806883677021688 68 -0.029787213176921727 69 -0.21497956083850128 70 -0.2149222826107802
		 71 -0.21485773218435814 72 -0.39316276274561907 73 -0.39305987186280245 74 -0.39297412899006973
		 75 -0.39288328031255676 76 -0.39280916254050002 77 -0.392745391182236 78 -0.39270365260430401
		 79 -0.55809294788316788 80 -0.55807903742999165;
createNode animCurveTL -n "front_left_steer_DRV_translateX";
	rename -uid "35962520-4417-E43A-260B-02A782931780";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_left_steer_DRV_translateY";
	rename -uid "9A5282AA-477D-A937-A7CA-6DA37A2CB435";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_left_steer_DRV_translateZ";
	rename -uid "35C81F7D-4061-746A-FB22-F2B5D6F23900";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "front_left_steer_DRV_rotateX";
	rename -uid "311E7AC6-4157-77D5-1642-E1B1BF32ABC6";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "front_left_steer_DRV_rotateY";
	rename -uid "DC8A52DC-4606-9D24-3B95-4EBFA919CD93";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -38.282805007207259 2 0 3 -0.0056357873285749474
		 4 -0.010235757955617788 5 -0.0072590740659118297 6 -0.012881972875345806 7 -0.016615163794337175
		 8 -0.017968526185480747 9 -0.016964110850791386 10 -0.016116263334824261 11 -0.01301334479488318
		 12 -0.019788780788009438 13 -0.016588939375644905 14 -0.010997117602533947 15 -0.017245143217836625
		 16 -0.013990585794618354 17 -0.0077472257361420049 18 -0.010943035297834736 19 -0.0036454604465907779
		 20 -0.006610104731042411 21 -0.00028081298473999871 22 0.00017696361273924734 23 -4.8976191269704143e-05
		 24 0.0032158909348207454 25 0.0032997884249507088 26 0.0047383467996065728 27 0.0030809333267234167
		 28 0.0028737128240079726 29 0.00068639750043107055 30 -0.0016665935742711474 31 -0.0037343098933493627
		 32 -0.0081200014917642005 33 -0.0090084403940131254 34 -0.015330598950673265 35 -0.01616987116300703
		 36 -0.021854418162530465 37 -0.023733715873934389 38 -0.026388492015845259 39 -0.031995318055322818
		 40 -0.026799762512608741 41 -0.031761115527031501 42 -0.028195166288651066 43 -0.028875577094737342
		 44 -0.030662368294042071 45 -0.025801436441870225 46 -0.026805052095414207 47 -0.024402449144889805
		 48 -0.020542274145996589 49 -0.019794959652181438 50 -0.013591595200670225 51 -0.012847283601890389
		 52 -0.0071373924300814221 53 -0.0052557848596195321 54 -0.0017209383869330615 55 0.00031640412006515335
		 56 0.0020622537919861312 57 0.0020485005005274433 58 0.0036037143592771484 59 -0.00037625837274368897
		 60 0.0021463577095963485 61 -0.0038084831876106489 62 -0.0018681895126441959 63 -0.0078907303492492323
		 64 -0.007521360389987056 65 -0.010140273006260952 66 -0.017368221548249102 67 -0.014488552629991573
		 68 -0.019569842449800472 69 -0.019093200765476447 70 -0.01999235103706741 71 -0.021674696230303811
		 72 -0.024027131740421752 73 -0.021034321058745784 74 -0.021176560178416313 75 -0.021027041134594041
		 76 -0.025897081155073713 77 -0.026030037804341179 78 -0.025448021192228783 79 -0.021902477548745046
		 80 -0.049866156902349565;
createNode animCurveTA -n "front_left_steer_DRV_rotateZ";
	rename -uid "E8933E8A-4417-B85A-D2DB-E98980696BC9";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_left_spin_DRV_translateX";
	rename -uid "7088751D-4CE7-9B0E-B733-A78E9820C4C4";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_left_spin_DRV_translateY";
	rename -uid "03E15A56-45AA-F8C5-84C7-E39BC2CED446";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_left_spin_DRV_translateZ";
	rename -uid "E19DC07F-4F93-FBAE-2A96-B5B0B5E3A950";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "front_left_spin_DRV_rotateX";
	rename -uid "F135F075-4999-8458-D4CD-989F9761E863";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0.61564422123999674 3 2.5359823939267709
		 4 5.6826396094124565 5 9.9948062912896063 6 15.42284704175489 7 21.915922213647764
		 8 29.428346615141024 9 37.909049013603735 10 47.32515672552956 11 57.597967273905951
		 12 68.711837405285124 13 80.607177663711767 14 93.228484493490868 15 106.55194437787188
		 16 120.51772791378394 17 135.08659654647693 18 150.20251177247295 19 165.82321463408078
		 20 181.90636650238176 21 198.38778170428995 22 215.23240542985866 23 232.33856371623526
		 24 249.70905819725451 25 267.21994053705527 26 284.85792588551743 27 302.52560639578093
		 28 320.1780963058668 29 337.75328686450274 30 355.17676323398325 31 372.41889611047242
		 32 389.38689598287442 33 406.07052794658443 34 422.3762874369329 35 438.29256551596586
		 36 453.73882243260687 37 468.69215740817333 38 483.0844104960409 39 496.87501658831417
		 40 510.01720946242892 41 523.11324319920618 42 536.76792675577406 43 550.90487972463939
		 44 565.53185667609466 45 580.54841190301863 46 595.93703574703682 47 611.63790024118509
		 48 627.6081432300092 49 643.8025790099872 50 660.16958422661446 51 676.66859075697573
		 52 693.24884283863139 53 709.86840939212823 54 726.48236566898333 55 743.04544178396611
		 56 759.52583203235611 57 775.86650760465147 58 792.04794240757133 59 808.00586957097073
		 60 823.72393493963 61 839.13749102999952 62 854.22668408281845 63 868.92669067671784
		 64 883.21111744832024 65 897.02904553723715 66 910.32891004754413 67 923.0576367251648
		 68 935.16091058027484 69 946.61564404838396 70 957.32677138487782 71 967.26387761813749
		 72 976.38726983049116 73 984.62167995799052 74 991.90868729607053 75 998.2201990179226
		 76 1003.4902917604969 77 1007.6804374255228 78 1010.7304104561318 79 1012.6127478342664
		 80 1013.2459764337369;
createNode animCurveTA -n "front_left_spin_DRV_rotateY";
	rename -uid "FA3A46D5-4FD7-5C96-C2CC-DD8CBB831843";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "front_left_spin_DRV_rotateZ";
	rename -uid "5E85F04F-4BF6-933A-47C6-829692B06AC5";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_right_suspension_DRV_translateX";
	rename -uid "AD15740D-4B91-A135-BDD1-50A38A804E46";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 79.884106728875437 2 79.883389742446866
		 3 79.88126951455331 4 79.879048892784908 5 79.874531223227152 6 79.867871097706185
		 7 79.859784081009892 8 79.851386522282624 9 79.843103734588993 10 79.835784108634144
		 11 79.824645983710298 12 79.815248477097512 13 79.808775102573009 14 79.798646769600765
		 15 79.791101025701707 16 79.787132401333253 17 79.781764986156659 18 79.781596633938264
		 19 79.779448680156165 20 79.783445035705554 21 79.787490198311289 22 79.79292595603377
		 23 79.801222568485201 24 79.811084691383158 25 79.823451421264451 26 79.835338031952986
		 27 79.849871108183308 28 79.862598259715654 29 79.877762352703741 30 79.890326022055064
		 31 79.904990623798753 32 79.916165927066785 33 79.929571655216762 34 79.940344794803039
		 35 79.952060796857381 36 79.962474304353663 37 79.972437553541951 38 79.983011771926328
		 39 79.99095912904049 40 80.000145940320252 41 80.008596295803244 42 80.017763889422937
		 43 80.02808635252957 44 80.03796754305867 45 80.049332609558391 46 80.061324961451263
		 47 80.0735616167904 48 80.087581446701122 49 80.100649352766666 50 80.116132932387757
		 51 80.129846230778838 52 80.145400653471725 53 80.15887199040165 54 80.172410771194706
		 55 80.185643660886655 56 80.195741723948899 57 80.206624222654014 58 80.211796860503966
		 59 80.218918202275702 60 80.220287800883185 61 80.22299452643648 62 80.22072969820411
		 63 80.218917588114763 64 80.214618304182466 65 80.206640307153236 66 80.199876112510509
		 67 80.190466365535514 68 80.181749589541795 69 80.172360618401981 70 80.162676695025951
		 71 80.152750571562351 72 80.144274990754099 73 80.136318289540952 74 80.129280223690358
		 75 80.122007354321369 76 80.116001711486277 77 80.111562253600695 78 80.109049649719665
		 79 80.106878168677909 80 80.106211811030803;
createNode animCurveTL -n "front_right_suspension_DRV_translateY";
	rename -uid "D82A1C77-40B7-8A23-E32D-CE8F1C645891";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 27.389978940520201 2 27.361047590588193
		 3 27.275765033650586 4 27.135987443424831 5 26.944448518802808 6 26.703363087127428
		 7 26.414962293031124 8 26.103702488751715 9 25.855661939611238 10 25.580194181671992
		 11 25.279693129228271 12 25.081944738982521 13 24.942693701204938 14 24.794990104005322
		 15 24.851811757887212 16 24.948513604345649 17 25.168177869726385 18 25.54937899036517
		 19 25.937833886054086 20 26.675647066055561 21 27.364297680518085 22 28.328128792371622
		 23 29.275055748693887 24 30.420758016034618 25 31.558147955939596 26 32.796319235590737
		 27 34.031162947731623 28 35.253569896961679 29 36.479159504413786 30 37.584691153745261
		 31 38.700990842310574 32 39.601154163523944 33 40.523119601180696 34 41.204125612096028
		 35 41.867924236490339 36 42.341359387357684 37 42.717903760449055 38 43.019530456959266
		 39 43.11496174687332 40 43.205918521071951 41 43.176704139195117 42 43.016907267667555
		 43 42.897695021771355 44 42.469426607518287 45 42.029662841893604 46 41.492398503939931
		 47 40.793624645555319 48 40.072384671402553 49 39.161137161071473 50 38.260759737143999
		 51 37.208726457662834 52 36.167502686882678 53 35.062269443981812 54 33.959171766236999
		 55 32.878317359505701 56 31.817969796552283 57 30.819635756936442 58 29.88918549035683
		 59 29.031762091654919 60 28.300737832864975 61 27.621555624584104 62 27.135450422965853
		 63 26.66349797394016 64 26.416782640100614 65 26.199211195935128 66 26.10603700269106
		 67 26.126593820206637 68 26.146102831595215 69 26.325332523585303 70 26.52337737699051
		 71 26.707103526597308 72 26.962037275387807 73 27.238579409960636 74 27.483269702667634
		 75 27.695215692504014 76 27.872205144080908 77 28.012923905766797 78 28.124081982711765
		 79 28.277580562543825 80 28.306573935362159;
createNode animCurveTL -n "front_right_suspension_DRV_translateZ";
	rename -uid "09E117D1-4627-CA67-A173-5C827B2867A9";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -181.00612805842627 2 -180.62096308644917
		 3 -179.48563951953886 4 -177.62506097246106 5 -175.07529184461239 6 -171.86557133918217
		 7 -168.02597751093771 8 -163.58168353444111 9 -158.55829723136557 10 -152.98002640730468
		 11 -146.89377539541283 12 -140.30234216852779 13 -133.24461185571099 14 -125.75493571585596
		 15 -117.84308842542229 16 -109.54945074850636 17 -100.8965927951796 18 -91.920706564465291
		 19 -82.644630868649088 20 -73.104244141292696 21 -63.32650001762925 22 -53.348233051608972
		 23 -43.215033605721466 24 -32.940981368560657 25 -22.584255987094469 26 -12.164031374156499
		 27 -1.7270068244847607 28 8.6973888360343459 29 19.074642869087377 30 29.367759523563166
		 31 39.551518927686764 32 49.585268982351437 33 59.448763082013564 34 69.101352822347124
		 35 78.52340609061234 36 87.675306781385245 37 96.537827459952751 38 105.07157158418408
		 39 113.25110669788086 40 121.04736547625988 41 128.81779685951173 42 136.91819771839573
		 43 145.30924250989247 44 153.98144890611761 45 162.88646114512403 46 172.00960960328473
		 47 181.31098388688241 48 190.77193052619515 49 200.35530827761272 50 210.04131282945977
		 51 219.79697951238188 52 229.59947570637812 53 239.42305332528812 54 249.24185734411174
		 55 259.03195745782949 56 268.77423007450085 57 278.436966215849 58 288.00993126477488
		 59 297.45310346400612 60 306.76104759770647 61 315.88920413139209 62 324.83194842059538
		 63 333.54325793186564 64 342.01227782136272 65 350.20443089127446 66 358.08859583099945
		 67 365.63240307456414 68 372.8060492546407 69 379.5905722079375 70 385.93296211255449
		 71 391.81803833590709 72 397.21612205211778 73 402.0870403502251 74 406.39669166753441
		 75 410.13026979799093 76 413.24793262480614 77 415.72706676319103 78 417.53176630140462
		 79 418.63790940461649 80 419.01223831293584;
createNode animCurveTA -n "front_right_suspension_DRV_rotateX";
	rename -uid "1016A0F0-4D19-79CB-50F1-C89633F37CD2";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 4.3026514738477077 2 4.3026514776170375
		 3 4.3026514887736189 4 4.3026515045888569 5 4.3026515263374687 6 4.3026515528823799
		 7 4.3026515845699205 8 2.866753192330342 9 2.866753214393984 10 2.8667532332346859
		 11 2.8667532510901959 12 1.2021998429371552 13 1.2021998462221422 14 1.2021998457084033
		 15 -0.5660321190184735 16 -0.56603211730374536 17 -2.3032947892374906 18 -2.3032947805976032
		 19 -2.3032947668121375 20 -3.8773749382925589 21 -3.8773749270766111 22 -5.1701535851278271
		 23 -5.1701535828806211 24 -6.0868374288249179 25 -6.0868374284469704 26 -6.5618502765323452
		 27 -6.5618502740766074 28 -6.5618511238133514 29 -6.5618511324794619 30 -6.0868382683599114
		 31 -6.0868383046575332 32 -5.1701553592409306 33 -5.1701554162109771 34 -3.8773786844548712
		 35 -3.877378731676981 36 -2.303297743314638 37 -2.3032977600564988 38 -0.5660334016254791
		 39 -0.56603339949303888 40 -0.56603339423398968 41 1.2021995962068515 42 1.202199572951298
		 43 2.8667472708895954 44 2.8667471870900596 45 2.8667470897672365 46 4.3026512411653268
		 47 4.3026510956876001 48 5.4050705190415727 49 5.4050703837658602 50 6.0965833675045564
		 51 6.0965832944912739 52 6.3312315909136725 53 6.3312315830059234 54 6.3312315971124615
		 55 6.0961671049646187 56 6.096167134186472 57 5.4118431600965371 58 5.4118431781789242
		 59 4.331116240965545 60 4.331116245817876 61 2.9368408605554399 62 2.9368408605619378
		 63 2.9368408606427181 64 1.3370116826551304 65 1.337011681286862 66 -0.34315451867670932
		 67 -0.34315451769179367 68 -0.34315451666521518 69 -1.9718976407119189 70 -1.9718976288690833
		 71 -1.9718976163450168 72 -3.4227710748834945 73 -3.4227710455065039 74 -3.4227710224134062
		 75 -3.4227709993222271 76 -3.4227709815331346 77 -3.4227709669824997 78 -3.4227709578372911
		 79 -4.5856706861646108 80 -4.5856706820698792;
createNode animCurveTA -n "front_right_suspension_DRV_rotateY";
	rename -uid "481DDFD6-4642-02C6-022B-A69C3547D3B5";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0.023905331222134164 2 0.024025108467359925
		 3 0.024376180175827464 4 0.024865356865420237 5 0.025522749938718035 6 0.026302864543807609
		 7 0.027204838143991113 8 0.027388944652523242 9 0.028295646414980443 10 0.02904750781951515
		 11 0.029742517618067753 12 0.027925239117804441 13 0.028244587913721468 14 0.02819488365848825
		 15 0.02418650136030006 16 0.023771784602690547 17 0.018118943810657182 18 0.017426449110522681
		 19 0.016260578239341992 20 0.010191298428222041 21 0.0092140895301602837 22 0.0035427292206491111
		 23 0.0031152748946825654 24 -0.00075019460141610283 25 -0.00039579268469991532 26 -0.0016177124291671544
		 27 -0.00041303663823496144 28 0.0013131781941340334 29 0.0032183181009890604 30 0.0075640552987568813
		 31 0.0098091908904864179 32 0.015943104610039557 33 0.018064681841842258 34 0.024814322634676683
		 35 0.026374045473182138 36 0.03260544581289309 37 0.033328853999714463 38 0.03815888076810886
		 39 0.037833399227248127 40 0.037018462962906049 41 0.03965143024482732 42 0.038016420790783781
		 43 0.038035430530137637 44 0.035425005124599902 45 0.032128210617748995 46 0.029436593184662355
		 47 0.025395656200806228 48 0.020955838647347829 49 0.016592578637561757 50 0.01150335501129033
		 51 0.0073480426394131474 52 0.0029110987935005795 53 -0.00055444788311192084 54 -0.0038570171566746094
		 55 -0.0056588835530200048 56 -0.0079609198603113988 57 -0.0071099630792853859 58 -0.0085102134064646319
		 59 -0.0049629747996150489 60 -0.0056544524105680031 61 0.00012456977412273414 62 -0.00017328616179429889
		 63 -0.00045876791418202739 64 0.0068408390844663398 65 0.0063308134134504009 66 0.013838251932832031
		 67 0.013139746745156302 68 0.012369783383862109 69 0.018977285428943502 70 0.017908688765950694
		 71 0.01670441800702057 72 0.021982906058292041 73 0.020663102603271789 74 0.019563204660325306
		 75 0.018397766817588753 76 0.017446922650634328 77 0.016628802409414754 78 0.016093335979441875
		 79 0.020408862297391181 80 0.020265031062410382;
createNode animCurveTA -n "front_right_suspension_DRV_rotateZ";
	rename -uid "32B5D18F-4FAA-49D4-3740-5AB21364F642";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -1.0246966108215048 2 -1.0246875991501221
		 3 -1.0246611855949133 4 -1.0246243814455989 5 -1.0245749212126123 6 -1.0245162277883522
		 7 -1.0244483660670634 8 -1.0026047152971123 9 -1.0025593112249107 10 -1.0025216609506984
		 11 -1.0024868575817896 12 -0.94801942297782182 13 -0.94801272130670999 14 -0.94801376437177376
		 15 -0.86242889099998676 16 -0.86242479382800719 17 -0.74828359278424572 18 -0.74825573943647949
		 19 -0.74820884607180549 20 -0.60913897140390916 21 -0.60907273964884512 22 -0.44974172213288144
		 23 -0.44970304524405469 24 -0.27559828636383393 25 -0.27563607865804751 26 -0.092720773719411981
		 27 -0.092859346669027426 28 0.092755824185840122 29 0.092536677347261911 30 0.27487126502447284
		 31 0.27463185086262876 32 0.44797844534370607 33 0.44778648088341072 34 0.60676621825131372
		 35 0.60666050565400731 36 0.74624405301437624 37 0.74621495623118339 38 0.86181375076735978
		 39 0.86181696635250937 40 0.86182501749085616 41 0.94943781150406936 42 0.94940350013481967
		 43 1.0058824628288887 44 1.00575174321255 45 1.0055866529997284 46 1.0287104274901966
		 47 1.0284063998389177 48 1.017404891416678 49 1.0169920523041092 50 0.97235389944737916
		 51 0.97191007527343232 52 0.89537006953918352 53 0.89498555743561981 54 0.89461912813070554
		 55 0.78906628643762422 56 0.78882042548077047 57 0.65778105761787653 58 0.65764840296319516
		 59 0.50529565977643365 60 0.50524328964664555 61 0.33634324910834862 62 0.33632796836012135
		 63 0.33631332243819789 64 0.15614688207617938 65 0.15613497833576423 66 -0.029553640675927948
		 67 -0.029549457155155206 68 -0.029544845653688725 69 -0.2146159834467212 70 -0.21457919198127967
		 71 -0.21453772929756035 72 -0.39276024541754412 73 -0.39268130824555453 74 -0.39261552357781954
		 75 -0.39254581898321944 76 -0.39248894919234389 77 -0.39244001759218583 78 -0.39240799145745853
		 79 -0.55775636478570512 80 -0.55774482860200914;
createNode animCurveTL -n "front_right_steer_DRV_translateX";
	rename -uid "3F37B953-4EC1-A92C-C7C7-8BBBEA56A66C";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_right_steer_DRV_translateY";
	rename -uid "48AC0288-41D3-44FA-962B-E09F4F9BE4B8";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_right_steer_DRV_translateZ";
	rename -uid "E12681E6-4326-671C-B5D4-6EBD4C4B63AD";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "front_right_steer_DRV_rotateX";
	rename -uid "C1CB0054-40A7-8433-57A9-ACA0B89CDDC4";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "front_right_steer_DRV_rotateY";
	rename -uid "EF99F865-4494-28EA-57C5-2AAE1AC87F54";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -27.34583074315778 2 0 3 -0.0056354177840080722
		 4 -0.010234539037876028 5 -0.0072584609933478922 6 -0.012880042304377485 7 -0.016611952268665794
		 8 -0.01796477023188358 9 -0.016960763027058186 10 -0.016113241759846846 11 -0.013011374649750903
		 12 -0.019784225412523233 13 -0.016585737978770863 14 -0.010995710621398863 15 -0.017241683564601682
		 16 -0.013988308667864125 17 -0.0077465274404223015 18 -0.010941642120472141 19 -0.0036453058241701542
		 20 -0.0066095963733653965 21 -0.00028081206721255992 22 0.0001769639771196023 23 -4.8976163359958556e-05
		 24 0.003216011273428319 25 0.0032999151244715872 26 0.0047386080540822934 27 0.0030810437768650596
		 28 0.0028738089160366123 29 0.00068640298245546444 30 -0.001666561256820606 31 -0.0037341476421378183
		 32 -0.0081192343823841152 33 -0.0090074962466075298 34 -0.01532786477206557 35 -0.016166829455052444
		 36 -0.021848862265822309 37 -0.023727163515512212 38 -0.026380392074077226 39 -0.031983411194514692
		 40 -0.026791408164581195 41 -0.031749382310323516 42 -0.028185919457223912 43 -0.028865878662714704
		 44 -0.030651432695918801 45 -0.02579369283158597 46 -0.026796694449709457 47 -0.024395522393173982
		 48 -0.020537365300775556 49 -0.019790401431830952 50 -0.013589446092441596 51 -0.012845363413639394
		 52 -0.0071367997379076561 53 -0.0052554634678814082 54 -0.0017209039275057024 55 0.00031640528492041969
		 56 0.0020623032778038669 57 0.0020485493284906737 58 0.0036038654733946702 59 -0.00037625672550492805
		 60 0.0021464113140852994 61 -0.0038083144270542246 62 -0.0018681489039964745 63 -0.0078900059455845294
		 64 -0.007520702215721215 65 -0.010139076722627738 66 -0.017364712340830053 67 -0.01448611053306724
		 68 -0.019565387304524662 69 -0.01908895997223637 70 -0.019987701466815978 71 -0.021669231325347885
		 72 -0.024020416392098887 73 -0.021029174264491229 74 -0.021171343549732213 75 -0.021021897901871638
		 76 -0.025889280036664283 77 -0.026022156389994427 78 -0.025440488234342865 79 -0.021896897192683101
		 80 -0.049837240391768248;
createNode animCurveTA -n "front_right_steer_DRV_rotateZ";
	rename -uid "0332941E-432E-B850-AF31-6BA6B4E4903A";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_right_spin_DRV_translateX";
	rename -uid "11189FE8-457D-3FDE-BB66-78952098E67A";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_right_spin_DRV_translateY";
	rename -uid "2CE5EA67-4C18-A34B-430F-E79F491A17B5";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "front_right_spin_DRV_translateZ";
	rename -uid "07852C89-4133-61F3-B573-25B258278C92";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "front_right_spin_DRV_rotateX";
	rename -uid "D7F3088E-4EEB-CCEB-58CE-0EB5A4A98F9B";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0.63259560004378779 3 2.5512015278013576
		 4 5.6954302943691433 5 10.004336724577694 6 15.428506447374115 7 21.91711274268409
		 8 29.424655293126641 9 37.900234043777317 10 47.312027391199209 11 57.580895758331799
		 12 68.693415190228293 13 80.589197586178486 14 93.213020577438257 15 106.54508918809439
		 16 120.52220366786767 17 135.10843064750696 18 150.24791762482423 19 165.89335484858452
		 20 182.01417582606391 21 198.53209535951271 22 215.42289434726368 23 232.57338618456245
		 24 249.99280358872147 25 267.55049980755319 26 285.23333603307509 27 302.94408185683818
		 28 320.63128625477066 29 338.240178022338 30 355.68548445223706 31 372.9495580129842
		 32 389.92537797648964 33 406.61940821017498 34 422.92549138650969 35 438.84253840871992
		 36 454.2856206160036 37 469.23390337265306 38 483.62292815675761 39 497.40775141201601
		 40 510.5466457130791 41 523.64121829244982 42 537.29442185835046 43 551.43298885641082
		 44 566.06494622811317 45 581.08970108476842 46 596.49029897569164 47 612.20887926434568
		 48 628.19786689257319 49 644.42034312397107 50 660.81281549199969 51 677.34809299933386
		 52 693.95985682361629 53 710.61869399767681 54 727.26913933217497 55 743.86735844234215
		 56 760.38167270475196 57 776.75166177114613 58 792.95970809482901 59 808.93828133720592
		 60 824.67198787017514 61 840.0960977603811 62 855.18831812073142 63 869.88982229870737
		 64 884.16713726283342 65 897.97710385561493 66 911.26412439373348 67 923.9767020259294
		 68 936.06549635916497 69 947.50233910014458 70 958.19549691914483 71 968.1176302318803
		 72 977.22445447631753 73 985.44595469696537 74 992.72010784343308 75 999.02191724851946
		 76 1004.2841407307437 77 1008.4686064666371 78 1011.5155894296923 79 1013.3931389978005
		 80 1014.0258331555073;
createNode animCurveTA -n "front_right_spin_DRV_rotateY";
	rename -uid "AAA8B430-4FF0-1D86-D071-08B292E7CD2D";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "front_right_spin_DRV_rotateZ";
	rename -uid "040FEC0A-4BBD-C6A6-64C1-A395FE8688D2";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_left_suspension_DRV_translateX";
	rename -uid "BFB5D0CB-4C18-5F11-B488-60A73C187980";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -80.082594470914458 2 -80.082925250872833
		 3 -80.083893793535154 4 -80.084560447154104 5 -80.086800564315723 6 -80.089978918694371
		 7 -80.093675392294571 8 -80.097148731372741 9 -80.100316355740262 10 -80.10300563688331
		 11 -80.107690313677551 12 -80.111216080920627 13 -80.113335034802887 14 -80.117910557722155
		 15 -80.121376880385199 16 -80.123663379124622 17 -80.127580301901617 18 -80.129192448553894
		 19 -80.133404579344798 20 -80.135129860321726 21 -80.137908240597966 22 -80.141081331697393
		 23 -80.142909546353025 24 -80.14464611553781 25 -80.144432757699974 26 -80.144785911391793
		 27 -80.142110830385519 28 -80.140192158153141 29 -80.134486058332044 30 -80.129590764978602
		 31 -80.120503057503669 32 -80.113075733380981 33 -80.100910728056945 34 -80.089697092072313
		 35 -80.075422697170481 36 -80.06104371909943 37 -80.046098707181969 38 -80.028962231445732
		 39 -80.015585814840662 40 -79.999747568802619 41 -79.985159881543794 42 -79.969624012059157
		 43 -79.952555351327632 44 -79.937510398400846 45 -79.92136025427898 46 -79.905756067468644
		 47 -79.892122463921851 48 -79.877720972204301 49 -79.867443912907859 50 -79.855871189374056
		 51 -79.849031374999299 52 -79.841719923605581 53 -79.838289642629988 54 -79.835880524342471
		 55 -79.8344909360586 56 -79.835936100306654 57 -79.836841078311082 58 -79.841286983750805
		 59 -79.843880566412537 60 -79.849125049790857 61 -79.852705554437989 62 -79.858132078764669
		 63 -79.86223011049421 64 -79.866897082999586 65 -79.872586750823388 66 -79.876888810525742
		 67 -79.882455598362768 68 -79.886670691527428 69 -79.891074114461617 70 -79.895813535092145
		 71 -79.900468412213669 72 -79.904201326402642 73 -79.907824326983317 74 -79.911169630239669
		 75 -79.914890200387291 76 -79.917931200676662 77 -79.920187720302806 78 -79.921337136583318
		 79 -79.922331098163781 80 -79.922669847555525;
createNode animCurveTL -n "rear_left_suspension_DRV_translateY";
	rename -uid "D381EAEC-4A05-1657-1837-72B470C38C67";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 38.407999137892361 2 38.446502161520883
		 3 38.559995652159422 4 38.746006287163233 5 38.896679169628371 6 39.153068749521132
		 7 39.465512173189957 8 39.827199711841459 9 40.23580716801397 10 40.545943566089164
		 11 40.892848196283509 12 41.268229465801852 13 41.564450680839677 14 41.775556812445686
		 15 42.003417000551515 16 42.070374277508044 17 42.063500989262614 18 42.018153391237824
		 19 41.737091448723163 20 41.454930351943801 21 40.951000881670581 22 40.397254998502923
		 23 39.700804557462106 24 38.912152670228281 25 38.027910867793686 26 37.07040231067991
		 27 36.064996188647712 28 35.025091742500386 29 33.983564549413153 30 32.957229784383578
		 31 31.973836818285434 32 31.053671392472154 33 30.210509764149094 34 29.472834897344661
		 35 28.820417094981828 36 28.315304012081462 37 27.865306003619892 38 27.610527979821804
		 39 27.316804522424242 40 27.302311121327207 41 27.28267322547174 42 27.32177092420617
		 43 27.527475822351121 44 27.739810409645905 45 28.161601605778003 46 28.610073519898492
		 47 29.203210651313135 48 29.861812920154605 49 30.611126694167069 50 31.427963272025913
		 51 32.286361236778873 52 33.195159371696164 53 34.102074944271159 54 35.021338355206247
		 55 35.928008602063841 56 36.757286668076297 57 37.580068277469209 58 38.269969288094018
		 59 38.935306038249728 60 39.462773738837839 61 39.916679857505599 62 40.282892226197035
		 63 40.503984195555802 64 40.71286011759765 65 40.73314675759142 66 40.713317600992589
		 67 40.694314978802616 68 40.47045855462293 69 40.269366474295538 70 40.081386637723675
		 71 39.786081407882619 72 39.491314698198941 73 39.225370123307215 74 38.989996389002613
		 75 38.755649181214864 76 38.520177767141973 77 38.332939949674383 78 38.196624972729666
		 79 38.113248661180705 80 38.084984143603023;
createNode animCurveTL -n "rear_left_suspension_DRV_translateZ";
	rename -uid "56808630-43A7-84C2-0A7D-4F9A7FF3737A";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -420.80475547833998 2 -420.417103544376
		 3 -419.27436040605056 4 -417.40182598115911 5 -414.83822262181798 6 -411.6084335306623
		 7 -407.74357507139365 8 -403.26984835506971 9 -398.21596789897012 10 -392.60956188514245
		 11 -386.49092491925279 12 -379.87099834270265 13 -372.79055477549008 14 -365.28267417702159
		 15 -357.36344299307279 16 -349.07333000807051 17 -340.43629057290536 18 -331.48597189232413
		 19 -322.24937592668959 20 -312.76063414432883 21 -303.04122600601289 22 -293.12750872491142
		 23 -283.05478852696274 24 -272.83958467861595 25 -262.529660142789 26 -252.14409949437322
		 27 -241.72482106868574 28 -231.30066070121745 29 -220.9059451698887 30 -210.5802261792561
		 31 -200.34951987278515 32 -190.2628011725227 33 -180.337963244066 34 -170.62868775016875
		 35 -161.14878446852066 36 -151.95099328271479 37 -143.04785497753863 38 -134.48702368034665
		 39 -126.29003096588465 40 -118.49074664691071 41 -110.72445955415289 42 -102.63910070608257
		 43 -94.271828041199683 44 -85.637274479372678 45 -76.780206361564197 46 -67.707580556958277
		 47 -58.464982854262374 48 -49.059465532710028 49 -39.531447789591816 50 -29.891440200461112
		 51 -20.172515019476275 52 -10.392883504733037 53 -0.57716100638133172 54 9.2494878268633656
		 55 19.0626026501564 56 28.840434089311785 57 38.550303425713921 58 48.174836236115532
		 59 57.675607342322479 60 67.036558121086927 61 76.217415742487603 62 85.201843837588143
		 63 93.948658770150786 64 102.44111952972706 65 110.64389231106122 66 118.52967857213969
		 67 126.0682478124311 68 133.22612145167503 69 139.98721656603868 70 146.30697032251075
		 71 152.16496433618534 72 157.5338497881875 73 162.37770287235162 74 166.66470709529628
		 75 170.3771002714461 76 173.47652124505387 77 175.94109691746348 78 177.735460214749
		 79 178.83292288420037 80 179.20499568846034;
createNode animCurveTA -n "rear_left_suspension_DRV_rotateX";
	rename -uid "B472C41D-40AF-41B2-E3D3-4D9B2A1D0E79";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -5.5194739947871012 2 -5.5194740002467251
		 3 -5.5194740166512561 4 -5.5194740378781066 5 -4.4528196148428201 6 -4.4528196403654867
		 7 -4.4528196736162311 8 -4.452819711980573 9 -4.4528197548047741 10 -3.0646561907993788
		 11 -3.064656213134783 12 -3.0646562325740292 13 -1.461858011240261 14 -1.4618580160584917
		 15 -1.4618580195258011 16 0.23077305039879445 17 0.23077305052331426 18 1.881007376005118
		 19 1.8810073759141044 20 1.88100737590539 21 3.3611719762405059 22 3.3611719722259417
		 23 4.5592595485426122 24 4.5592595320090741 25 5.3876352806627441 26 5.3876352569831294
		 27 5.7884422844833407 28 5.7884422875232993 29 5.7362908118109051 30 5.7362908784530084
		 31 5.2390052304197274 32 5.2390053561494287 33 4.3370816449299356 34 4.3370817829022936
		 35 3.101739225391972 36 3.1017393236232791 37 1.6308657338880392 38 1.6308657760426093
		 39 0.042142590070890266 40 0.042142590651897391 41 0.04214259102778288 42 -1.5366006474484641
		 43 -1.536600647717798 44 -1.5366006390540976 45 -2.9787887039070555 46 -2.9787886742557999
		 47 -4.1702755830872045 48 -4.1702755423463245 49 -5.0185838392508737 50 -5.0185838095415196
		 51 -5.4592273090809496 52 -5.4592273002231835 53 -5.459227297584464 54 -5.4592281492730743
		 55 -5.459228154456734 56 -5.0185855854621106 57 -5.0185855864499693 58 -4.1702753718405825
		 59 -4.1702753731848032 60 -2.9787891335256926 61 -2.978789141228757 62 -1.5366042764907029
		 63 -1.536604284487286 64 -1.5366042913209697 65 0.042140511993735315 66 0.04214051212603618
		 67 0.042140512241049269 68 1.6308624060310373 69 1.6308624010368107 70 1.6308623967008995
		 71 3.1017354896515532 72 3.101735464848471 73 3.1017354417364102 74 3.1017354228391878
		 75 4.3370823667525693 76 4.3370823407511025 77 4.3370823151665805 78 4.337082296651233
		 79 4.3370822858072975 80 4.3370822821460751;
createNode animCurveTA -n "rear_left_suspension_DRV_rotateY";
	rename -uid "7F42D068-4E91-0963-D194-FB9E50B6E1B7";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -0.020737986112885329 2 -0.020893500966487826
		 3 -0.021353963670038688 4 -0.021935444066423043 5 -0.017801626082148893 6 -0.018826971901311849
		 7 -0.020084417351048711 8 -0.021443822019923606 9 -0.022865999575698567 10 -0.017310799501562661
		 11 -0.018640513141766204 12 -0.019724983321707926 13 -0.012781546335996562 14 -0.01360159007771509
		 15 -0.014162363017900137 16 -0.0064160225421454964 17 -0.00668640243504455 18 0.00070306394758905277
		 19 0.00042039186159353967 20 0.00038252166198697878 21 0.0058434031173660176 22 0.0051295643847040625
		 23 0.0081447019865773275 24 0.0065251159955769479 25 0.0066658033875685056 26 0.0039573982038653248
		 27 0.0013617359688977532 28 -0.002300152069759405 29 -0.0068683518995710782 30 -0.011099373629396295
		 31 -0.016433085145857965 32 -0.020668177402858433 33 -0.025407220137790155 34 -0.029223187586134451
		 35 -0.032213801473522742 36 -0.035291034647765292 37 -0.035830522417881774 38 -0.03812464089102701
		 39 -0.035826528648546262 40 -0.03706829157186764 41 -0.037849958643309929 42 -0.033374763648016857
		 43 -0.033391995789252456 44 -0.032833151889130024 45 -0.026549568348824368 46 -0.025289988170411792
		 47 -0.018452001567767481 48 -0.016626722731173871 49 -0.010363407090843857 50 -0.0082844488137715361
		 51 -0.0037310607397627619 52 -0.0018166347392725049 53 0.00036916320864139446 54 0.0014879976184291872
		 55 0.0029033523976537126 56 0.0010544961461375105 57 0.0015495255733935481 58 -0.0028791234299692021
		 59 -0.003225202426273807 60 -0.0092391963892002847 61 -0.010115628347463594 62 -0.016533272635455391
		 63 -0.017535927794934601 64 -0.018349407810596147 65 -0.024004663224789058 66 -0.02443024164448911
		 67 -0.024794275025418911 68 -0.028433810027341425 69 -0.028078122447984875 70 -0.027765625058313138
		 71 -0.029270995061944621 72 -0.028360895858440694 73 -0.027485735579797537 74 -0.02674890588442887
		 75 -0.026605839227561934 76 -0.025856992265262259 77 -0.025098354436519438 78 -0.02453470667632594
		 79 -0.024198497987443335 80 -0.024083924536419683;
createNode animCurveTA -n "rear_left_suspension_DRV_rotateZ";
	rename -uid "CCA1297A-4EE1-978D-E233-21B900B161F0";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0.55812058532155706 2 0.5581356130488252
		 3 0.55818010852815203 4 0.55823629820200249 5 0.39283257513941078 6 0.39291242211076899
		 7 0.39301034342693097 8 0.39311620463668928 9 0.39322695417487991 10 0.21489294311916077
		 11 0.21496413520603569 12 0.21502219710296197 13 0.029797508436213163 14 0.029818435767204592
		 15 0.029832746566007151 16 -0.15601227657763589 17 -0.15601336560602549 18 -0.33631201769202901
		 19 -0.33632130108758884 20 -0.33632254480446172 21 -0.50532949272835204 22 -0.50537141712367994
		 23 -0.65779853210343753 24 -0.65792768189544371 25 -0.78904423970691995 26 -0.78929966967717191
		 27 -0.89490497671809388 28 -0.89527619145785831 29 -0.97181327182397259 30 -0.97223829071861378
		 31 -1.016930636070368 32 -1.0173189668657103 33 -1.0284187921380434 34 -1.0287081999749266
		 35 -1.0057235913892073 36 -1.0058903420964205 37 -0.94962550064022566 38 -0.94969081803042255
		 39 -0.86221639973723452 40 -0.86221731308768856 41 -0.862217888025124 42 -0.74665982212146487
		 43 -0.74665935986623078 44 -0.74667435095253898 45 -0.60706716384857007 46 -0.6071327080778931
		 47 -0.44807610439531692 48 -0.44820919249499552 49 -0.27476815034008145 50 -0.27495071511219227
		 51 -0.092550462161252178 52 -0.092733425542246103 53 -0.092942324179096675 54 0.092764478533341618
		 55 0.092629211807978284 56 0.27558522556103771 57 0.27554175428684802 58 0.44963122465176902
		 59 0.44965645860004833 60 0.60892925524727937 61 0.60897486176113669 62 0.74799775196806184
		 63 0.74802464843016647 64 0.74804647022444848 65 0.86217244060414033 66 0.86217212759509254
		 67 0.8621718598518584 68 0.9477956328217908 69 0.94780575982041804 70 0.94781465712468682
		 71 1.0023903879130196 72 1.0024397047778619 73 1.0024871283558012 74 1.0025270560134734
		 75 1.0244765783160965 76 1.0245333718324632 77 1.0245909079000437 78 1.0246336556698805
		 79 1.0246591541683527 80 1.0246678435658991;
createNode animCurveTL -n "rear_left_steer_DRV_translateX";
	rename -uid "F2863596-47C0-2EE0-62E5-4EA5885353CB";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_left_steer_DRV_translateY";
	rename -uid "1F1740F8-4F37-9BF7-C92D-ABB784BD9BBD";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_left_steer_DRV_translateZ";
	rename -uid "780BC56E-40C5-42D5-E431-119429EDE4EB";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_left_steer_DRV_rotateX";
	rename -uid "503D6E46-48BC-3157-04D3-80863D208562";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_left_steer_DRV_rotateY";
	rename -uid "23EEC7C8-47A0-8317-DD70-D4BF57913EDA";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_left_steer_DRV_rotateZ";
	rename -uid "53A54D04-41EF-0FB2-0294-5FB0061D714D";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_left_spin_DRV_translateX";
	rename -uid "14DF7B25-4186-2151-8DB0-4DB4752139BF";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_left_spin_DRV_translateY";
	rename -uid "E49A6D2F-4E72-3460-272D-4DA47257B200";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_left_spin_DRV_translateZ";
	rename -uid "5A7D2D36-4FBA-5DF7-4F14-49892B7CC865";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_left_spin_DRV_rotateX";
	rename -uid "ACF368EF-4E07-B94A-370B-F7AC1EF6B0AB";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0.65647158553743745 3 2.5916557676206042
		 4 5.7627126101557575 5 10.088542449922414 6 15.548404617220744 7 22.082570373672084
		 8 29.646127652867992 9 38.190529411318614 10 47.652216308345736 11 57.979670033869333
		 12 69.153238278839481 13 81.095395316993233 14 93.752409682800717 15 107.10311392358514
		 16 121.07376996992714 17 135.62857891125367 18 150.71023472037356 19 166.28262937066799
		 20 182.27976365373542 21 198.68031843209806 22 215.4125905394267 23 232.42736060370041
		 24 249.69288385105381 25 267.13061978287891 26 284.70622941258949 27 302.34600120694927
		 28 319.99962723116602 29 337.60415470745704 30 355.09043572574058 31 372.41031721909491
		 32 389.47867674322708 33 406.2638811484116 34 422.67275380779239 35 438.68560970078062
		 36 454.20874643702297 37 469.23051489692762 38 483.66330477784589 39 497.48235596677767
		 40 510.62547005319954 41 523.71298529539672 42 537.33787580196247 43 551.44237037668245
		 44 565.99741722976387 45 580.93949602923999 46 596.24703099555313 47 611.85439992102067
		 48 627.74304574660289 49 643.84893145360775 50 660.15212537510331 51 676.59383344661865
		 52 693.14512477342021 53 709.75665730356707 54 726.38849809626902 55 742.99561581434477
		 56 759.53169386685738 57 775.95303663307448 58 792.21302214286618 59 808.26258096797721
		 60 824.06210620981017 61 839.55225769546541 62 854.70510751267545 63 869.44966942038343
		 64 883.7652041666413 65 897.5875450485745 66 910.87645835809019 67 923.58025205081492
		 68 935.64671005727337 69 947.04533402327888 70 957.69989514237363 71 967.58373796061323
		 72 976.64484231740278 73 984.81984597194651 74 992.05505198970332 75 998.3235010323566
		 76 1003.561597144777 77 1007.7267892071444 78 1010.7593062359678 79 1012.6140444858662
		 80 1013.2428561215701;
createNode animCurveTA -n "rear_left_spin_DRV_rotateY";
	rename -uid "5C8F4A45-4694-CC12-79DF-03A050E95A8F";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_left_spin_DRV_rotateZ";
	rename -uid "1FFB7E20-41D6-DD40-9F9F-BC9EE8E07711";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_right_suspension_DRV_translateX";
	rename -uid "41087CA0-47D6-3F6F-0E0D-399A86029F58";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 79.922424990428013 2 79.922099381787632
		 3 79.921144781875256 4 79.920434783162406 5 79.918250249377309 6 79.915097898599285
		 7 79.911388375755351 8 79.907821807929622 9 79.904470845994325 10 79.901580103359393
		 11 79.896569250724738 12 79.892546704942148 13 79.889892965236925 14 79.884612938795797
		 15 79.880249254400653 16 79.877114786688566 17 79.87207005956266 18 79.869383262260811
		 19 79.86393829268215 20 79.860896813739402 21 79.857090838263261 22 79.852637858526862
		 23 79.849792184489232 24 79.84701505840583 25 79.846546168875818 26 79.845510172136869
		 27 79.847906333584362 28 79.849583229461615 29 79.855471838889187 30 79.860585440761852
		 31 79.870301440531094 32 79.878306717433844 33 79.891443335678161 34 79.903587053501198
		 35 79.919014666945614 36 79.934541720115973 37 79.950639606966334 38 79.969038796688906
		 39 79.983369417941233 40 80.000268874947125 41 80.01577567826304 42 80.03221999052154
		 43 80.050200022844834 44 80.065943748731286 45 80.082722410716272 46 80.098803571016475
		 47 80.112677778716275 48 80.127193743759676 49 80.137273829906093 50 80.148505528539303
		 51 80.154712232663726 52 80.161233155076459 53 80.16362642113971 54 80.164923859172546
		 55 80.164995334311627 56 80.162321597927559 57 80.15998442193262 58 80.154409978245965
		 59 80.150458921770522 60 80.144212165750261 61 80.139511587699957 62 80.13324967149255
		 63 80.128418525614279 64 80.123087231750716 65 80.1172174552797 66 80.112624199341354
		 67 80.106951353725933 68 80.102886792752841 69 80.098597327450747 70 80.09405170473201
		 71 80.089797438017555 72 80.086370741526963 73 80.083052619565166 74 80.079997085084656
		 75 80.076658186276447 76 80.073949311783295 77 80.071940695181425 78 80.070926480593769
		 79 80.070041018171977 80 80.069739157263982;
createNode animCurveTL -n "rear_right_suspension_DRV_translateY";
	rename -uid "E04C26B6-4785-A71B-7F4F-839FA7F991BD";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 39.784244918474556 2 39.814302738493872
		 3 39.902910250494465 4 40.048063296454487 5 40.158619731512061 6 40.342214293467855
		 7 40.561887531122686 8 40.816126538167921 9 41.103288270966608 10 41.307386265951365
		 11 41.498634358788557 12 41.705449044978977 13 41.853666541419415 14 41.874243369195298
		 15 41.895880913898253 16 41.788540450950741 17 41.559290669337912 18 41.316933142698531
		 19 40.814888968875024 20 40.301190306746982 21 39.616220176578963 22 38.837298445166049
		 23 37.94942505127019 24 36.955658719149952 25 35.904957459467738 26 34.773014436273257
		 27 33.628419802407798 28 32.453526272265471 29 31.309724649499344 30 30.194058450104407
		 31 29.15192798645262 32 28.191050004493306 33 27.33449262898187 34 26.603875206162932
		 35 25.979544009953415 36 25.524654603050656 37 25.135175887545962 38 24.965854128451149
		 39 24.75659682613594 40 24.847179838862949 41 24.937356726190053 42 25.100989177197768
		 43 25.455610181405 44 25.818359247130523 45 26.424716107612042 46 27.062289711173129
		 47 27.857643246368035 48 28.734640325930052 49 29.702484108512373 50 30.758955627171041
		 51 31.851049566753503 52 33.006153757408505 53 34.160039757842206 54 35.316694772357188
		 55 36.476600603614386 56 37.523335513186908 57 38.589123285412995 58 39.467481579421886
		 59 40.355238664026963 60 41.057083591407434 61 41.703778037205673 62 42.233853620340369
		 63 42.605420006470204 64 42.966221880473078 65 43.081798750747758 66 43.173680690896596
		 67 43.257172066552279 68 43.085962892144501 69 42.95244971602942 70 42.825730445321611
		 71 42.554252687464924 72 42.289086807502812 73 42.049869204422436 74 41.837441056011812
		 75 41.609564906027863 76 41.376754241460027 77 41.191668383505636 78 41.056924966874405
		 79 40.974507102289252 80 40.946564457995187;
createNode animCurveTL -n "rear_right_suspension_DRV_translateZ";
	rename -uid "67B58CE9-461A-2FF8-2E6C-31A0AC31E2E0";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -420.75198479712344 2 -420.36417111939693
		 3 -419.22096243730476 4 -417.34816278021339 5 -414.78346813586546 6 -411.5529305061666
		 7 -407.68752468530721 8 -403.21377326387454 9 -398.16056561906231 10 -392.55507592873181
		 11 -386.43865147627366 12 -379.82260268234228 13 -372.74621785402428 14 -365.24403180346405
		 15 -357.33209622656034 16 -349.04883884969973 17 -340.4204890878832 18 -331.47827570699928
		 19 -322.24989691825516 20 -312.76941658829196 21 -303.05506309042937 22 -293.1460751209047
		 23 -283.07546596035013 24 -272.86007525316779 25 -262.5471682244916 26 -252.15589727548081
		 27 -241.72848564082682 28 -231.29397583063232 29 -220.88714324782734 30 -210.548508837735
		 31 -200.30399183966333 32 -190.20453940597199 33 -180.26688827041531 34 -170.54720112451457
		 35 -161.05764677218079 36 -151.85314800693561 37 -142.94460093852368 38 -134.38086520248808
		 39 -126.1834673051864 40 -118.38519298819079 41 -110.62142998875503 42 -102.54018503486093
		 43 -94.179114769817204 44 -85.551958387434397 45 -76.704548861083367 46 -67.641895098203236
		 47 -58.410653275644265 48 -49.016225431834457 49 -39.499557515720134 50 -29.869872602690258
		 51 -20.160254912266737 52 -10.388145138125436 53 -0.57789507705679055 54 9.2455745464698911
		 55 19.058059359567224 56 28.837427409551925 57 38.551404492793395 58 48.181303881356918
		 59 57.689744421115222 60 67.05868984461739 61 76.24891450772823 62 85.242536759068798
		 63 93.998150611489308 64 102.4993598820603 65 110.7083936324499 66 118.60016557427026
		 67 126.14409186016042 68 133.30422216649549 69 140.06709816256102 70 146.38834232579981
		 71 152.24553520636212 72 157.61299488987117 73 162.45532427757951 74 166.7409958852773
		 75 170.45117973334536 76 173.5485942788483 77 176.01111496174974 78 177.80394775142867
		 79 178.90049701679237 80 179.27225822241493;
createNode animCurveTA -n "rear_right_suspension_DRV_rotateX";
	rename -uid "7E175F77-4116-3141-23D7-53A849D30271";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -4.5856715519909912 2 -4.5856715565165667
		 3 -4.5856715701143669 4 -4.5856715877085765 5 -3.4227741819355901 6 -3.4227742015080582
		 7 -3.4227742270052408 8 -3.4227742564212438 9 -3.4227742892542112 10 -1.9718998512089003
		 11 -1.9718998655445195 12 -1.9718998780207764 13 -0.34315703133244424 14 -0.34315703246109547
		 15 -0.34315703327339114 16 1.3370096543830243 17 1.3370096551036801 18 2.9368383031095049
		 19 2.9368383029675398 20 2.936838302953952 21 4.3311164144642511 22 4.3311164092953236
		 23 5.4118403087088414 24 5.4118402890861796 25 6.0961662709286069 26 6.0961662441244195
		 27 6.3312311102884653 28 6.3312311136162132 29 6.096584983341109 30 6.0965850542170212
		 31 5.4050716528056633 32 5.4050717825690162 33 4.3026515224624102 34 4.3026516593289381
		 35 2.8667533178618925 36 2.8667534085999886 37 1.2021999350936421 38 1.2021999661399572
		 39 -0.56603217914352444 40 -0.56603218693979607 41 -0.56603219198451493 42 -2.3032950645360888
		 43 -2.3032950649534372 44 -2.3032950519954727 45 -3.8773752932940613 46 -3.8773752547528644
		 47 -5.1701538437789951 48 -5.1701537933054746 49 -6.0868375281675853 50 -6.0868374921309183
		 51 -6.5618502878736775 52 -6.5618502772175047 53 -6.5618502740421629 54 -6.5618511243054947
		 55 -6.5618511305480203 56 -6.0868382161521817 57 -6.0868382173529891 58 -5.170155165088862
		 59 -5.1701551667597485 60 -3.8773783708056917 61 -3.8773783808554056 62 -2.3032974662085923
		 63 -2.3032974782165785 64 -2.3032974884779009 65 -0.56603332581272936 66 -0.56603332759142677
		 67 -0.56603332913732474 68 1.2021994564314187 69 1.2021994527453019 70 1.2021994495450048
		 71 2.8667470132221613 72 2.8667469902893492 73 2.8667469689206468 74 2.866746951449187
		 75 4.302651137025415 76 4.3026511112294337 77 4.3026510858472147 78 4.3026510674783305
		 79 4.3026510567201779 80 4.3026510530879207;
createNode animCurveTA -n "rear_right_suspension_DRV_rotateY";
	rename -uid "8E542460-4713-509A-1456-D0B539EE0DCE";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -0.020728232441484747 2 -0.020883614398132595
		 3 -0.021343679178229217 4 -0.021924635293060574 5 -0.017791895088507356 6 -0.018816243974125988
		 7 -0.020072416073555175 8 -0.021430373917637382 9 -0.022850965743919614 10 -0.01729810407831044
		 11 -0.018626251699166655 12 -0.019709430009128101 13 -0.012771069029693214 14 -0.013590231494470192
		 15 -0.014150471096597906 16 -0.0064107323338323634 17 -0.0066809991732099099 18 0.00070256902204751638
		 19 0.00042012325153285927 20 0.00038229559863829892 21 0.0058401704063338706 22 0.0051270709355283033
		 23 0.0081417465961765231 24 0.006523249257898941 25 0.0066645975416770083 26 0.0039569666380964213
		 27 0.001361719049980977 28 -0.0023002524342424367 29 -0.0068687984071990997 30 -0.011100482209616486
		 31 -0.016434047782880459 32 -0.020669671760227288 33 -0.025406864316543792 34 -0.029222711868562977
		 35 -0.03220891652883185 36 -0.035285333174095324 37 -0.035819578883391046 38 -0.038112616687161691
		 39 -0.035810283731841738 40 -0.037051386599489498 41 -0.037832774968047669 42 -0.033355964650790021
		 43 -0.033373783087665171 44 -0.032816036123789707 45 -0.026534384193091658 46 -0.025276686258450129
		 47 -0.018442390641273294 48 -0.016619241323887167 49 -0.01035934727147695 50 -0.0082819804428348031
		 51 -0.0037303040830797625 52 -0.0018164648175817142 53 0.0003691697520185609 54 0.0014881895000728627
		 55 0.0029040456006661796 56 0.0010548446364552417 57 0.0015501868495607009 58 -0.002880488217129976
		 59 -0.0032269680953273187 60 -0.0092442209624671035 61 -0.01012160765075062 62 -0.016542138801862883
		 63 -0.017545740403243318 64 -0.018359940860398067 65 -0.024015643242040068 66 -0.024441402613199863
		 67 -0.024805502886122131 68 -0.028442710349773203 69 -0.028086644740671064 70 -0.027773805761447265
		 71 -0.029275581635721113 72 -0.028365142068129474 73 -0.027489673073792281 74 -0.026752593073314648
		 75 -0.02660639015564352 76 -0.025857508634883383 77 -0.025098838571928187 78 -0.024535168337943596
		 79 -0.024198946196455462 80 -0.024084368218761972;
createNode animCurveTA -n "rear_right_suspension_DRV_rotateZ";
	rename -uid "C1C4A305-461E-1237-9767-D2991C61B71B";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0.55777475411414634 2 0.55778721674190579
		 3 0.55782411688299016 4 0.55787071328348514 5 0.39251420677141102 6 0.39257547292171269
		 7 0.3926506043839918 8 0.39273182363748588 9 0.39281678902153777 10 0.21455954583966555
		 11 0.2146052736189116 12 0.21464256716861901 13 0.029547794815173101 14 0.029552701018230865
		 15 0.029556056456721793 16 -0.15613606943567013 17 -0.15614237731702113 18 -0.33629982641119743
		 19 -0.33631431656708072 20 -0.33631625721779801 21 -0.50522999643645816 22 -0.50528400413347585
		 23 -0.65767625005976926 24 -0.65782958056543428 25 -0.7889565674166733 26 -0.78924574644740508
		 27 -0.89489733048771347 28 -0.8953036364426461 29 -0.97186039033620231 30 -0.97231237178103214
		 31 -1.0169780175731373 32 -1.0173787802253706 33 -1.0284067082623436 34 -1.0286938009061781
		 35 -1.0055891422756604 36 -1.0057431971863171 37 -0.94935713507898745 38 -0.94940525546682819
		 39 -0.8618361560208837 40 -0.86182389460881215 41 -0.8618161749223604 42 -0.74621318197800424
		 43 -0.74621246528914043 44 -0.74623489885265903 45 -0.60664983475784273 46 -0.60673507708053542
		 47 -0.44775246618876996 48 -0.44791742825740383 49 -0.27457359684616328 50 -0.27479512064940625
		 51 -0.092477763890882983 52 -0.092697911381737191 53 -0.092949323281394644 54 0.092735692764398012
		 55 0.092572827881263794 56 0.27556538666017677 57 0.27551256493372106 58 0.44968164075112932
		 59 0.44971299092595435 60 0.60907458770504852 61 0.60913405391755193 62 0.74822085709550334
		 63 0.74826122375384463 64 0.74829397235841855 65 0.86242800191743851 66 0.8624322081933159
		 67 0.86243580531015585 68 0.94800882745776172 69 0.94801629964449441 70 0.94802286470216091
		 71 1.0025117987563976 72 1.0025573899048306 73 1.0026012298670561 74 1.0026381398651827
		 75 1.0244939266843021 76 1.0245502702220119 77 1.0246073502187905 78 1.0246497590291335
		 79 1.0246750553461563 80 1.0246836758398128;
createNode animCurveTL -n "rear_right_steer_DRV_translateX";
	rename -uid "655CFE59-4EED-CF22-E4E8-44B2CDC8B3E0";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_right_steer_DRV_translateY";
	rename -uid "3F9DEE64-45D0-D7F0-6FC1-2DB0620EE4E5";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_right_steer_DRV_translateZ";
	rename -uid "8A06FF21-4B48-FD77-3DF7-2BB87BF79BBA";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_right_steer_DRV_rotateX";
	rename -uid "0D698406-49EC-8D59-866B-439BB09DB808";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_right_steer_DRV_rotateY";
	rename -uid "2055821E-46A2-CE7F-6240-C8885D7B948E";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_right_steer_DRV_rotateZ";
	rename -uid "5A6C1FDF-478B-7E83-C482-319E5407FBEC";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_right_spin_DRV_translateX";
	rename -uid "98BE53B8-4ABA-C418-6D7F-E9ABB96EAF86";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_right_spin_DRV_translateY";
	rename -uid "08A4CB90-4EBC-F596-FA15-0493837BAB3D";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "rear_right_spin_DRV_translateZ";
	rename -uid "103030A9-4958-C8BD-4F8B-C7A74230BCFA";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_right_spin_DRV_rotateX";
	rename -uid "75F0255C-4AC8-0FBD-58B2-D3A531BB8B9D";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0.65548981552766705 3 2.5877624501969723
		 4 5.753201228268173 5 10.077609350826172 6 15.530377175684745 7 22.054727693865082
		 8 29.605892458115214 9 38.135109359434246 10 47.587033843361127 11 57.899237462284475
		 12 69.053796303571872 13 80.981320681343448 14 93.623762107469645 15 106.95669913025755
		 16 120.9164404683096 17 135.46173329724718 18 150.53563292556996 19 166.109943381509
		 20 182.10953487229963 21 198.52011902607111 22 215.26989270206781 23 232.3063364242303
		 24 249.6022125935545 25 267.07115632536869 26 284.68574919750313 27 302.36322105313121
		 28 320.05820266062995 29 337.70103354663399 30 355.22447740977248 31 372.57724836122355
		 32 389.67333420481509 33 406.48197119613133 34 422.90744096422804 35 438.93338132933155
		 36 454.46339861545817 37 469.48960535421111 38 483.92372806174461 39 497.73945688938664
		 40 510.88172619319363 41 523.96583471691611 42 537.58673221680874 43 551.68918880248111
		 44 566.24023426499332 45 581.18303146992605 46 596.49284699012014 47 612.10631674123977
		 48 628.00630160974208 49 644.12615362804206 50 660.45110786630096 51 676.91661713163626
		 52 693.49884912588175 53 710.14469744859809 54 726.81320987008041 55 743.46395807891372
		 56 760.03787170504768 57 776.50573082101141 58 792.80068494281534 59 808.89364465449842
		 60 824.72601358350414 61 840.25134904605284 62 855.43325083997468 63 870.20119404515333
		 64 884.54004040683446 65 898.37420224917673 66 911.67406219621648 67 924.38763321650697
		 68 936.45508881748435 69 947.85389720978048 70 958.508404563711 71 968.38878898946245
		 72 977.44489712993357 73 985.61499195787155 74 992.8459400325014 75 999.11000257929743
		 76 1004.3443898996478 77 1008.5058560286818 78 1011.535601952831 79 1013.3886838504044
		 80 1014.0169310854346;
createNode animCurveTA -n "rear_right_spin_DRV_rotateY";
	rename -uid "31183737-4C21-D138-9F26-6483C7F796C7";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "rear_right_spin_DRV_rotateZ";
	rename -uid "81960052-4FB9-03E5-B137-52B6047170C5";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTL -n "vehicle_chassisGround_DRV_translateX";
	rename -uid "ADD6F766-40C3-C10D-FAD6-E2ADF2834E4F";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -0.00013322737589904616 2 -0.00012611528178286505
		 3 -0.00010465033027416844 4 -0.00016276058555293935 5 -0.00020451439323050479 6 -0.00025187685706824607
		 7 -0.00031274585059727259 8 -0.00029079743773884796 9 -0.00013243076282471301 10 -0.00026461614648092224
		 11 -0.00044329412363553595 12 -0.00016413736912932473 13 -0.00013541677102795838
		 14 -0.00027841307319643121 15 0.0001349921468121672 16 9.7558251162199074e-05 17 0.00032013332667762891
		 18 0.00066318559707202718 19 0.0007284728201630851 20 0.001306896710892522 21 0.0012624752241418844
		 22 0.0016773373144601685 23 0.0016899053449946728 24 0.0020403256260539647 25 0.0020446402391394516
		 26 0.0021517803731143335 27 0.0020916421708652303 28 0.0019720848121230952 29 0.0018334090245131294
		 30 0.0015573662030657456 31 0.0013636344829505037 32 0.0010394495187444122 33 0.00082711491467368651
		 34 0.00057141763913099201 35 0.00037013755741206479 36 0.00024920035951474505 37 8.6847866466066936e-05
		 38 8.1960956400384976e-05 39 7.3452947638406103e-06 40 -5.1071534728212614e-08 41 -2.915656214702691e-06
		 42 5.3200024219386281e-05 43 3.4511111245285738e-05 44 0.00011682840281404328 45 0.00013289587948136776
		 46 0.00014015238203970808 47 0.00020623193993523397 48 0.00012921890144593166 49 0.00022541954820341699
		 50 0.00011901472894091011 51 0.00021632716864874424 52 0.00015874537940240973 53 0.00020542525432550314
		 54 0.00022421473931982195 55 0.00017459052689342244 56 0.00031909420763474394 57 0.00022383543677046967
		 58 0.00042511595573385864 59 0.00033661164758914101 60 0.00043461926242344411 61 0.00042148868878896659
		 62 0.00027739072660336371 63 0.0004244838072687503 64 -4.6725405846000812e-05 65 0.00015073586272089652
		 66 -8.6645437099720088e-05 67 -0.00032249218874977792 68 -0.00016640022092093417
		 69 -0.00046140183116976193 70 -0.00067824988833375759 71 -0.00054598867721330688
		 72 -0.00065448433698165069 73 -0.0007673509855321808 74 -0.00090318374624440579 75 -0.00081733593744163894
		 76 -0.00074888305837203788 77 -0.00078794596682839812 78 -0.00079994205312406623
		 79 -0.00080758941943815353 80 -0.00081003950227504699;
createNode animCurveTL -n "vehicle_chassisGround_DRV_translateY";
	rename -uid "0AF18844-4DF6-939B-DEC1-7D90673704A5";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -0.043093174521297378 2 -0.04057247261506336
		 3 -0.03313921149904351 4 -0.050780036562563378 5 -0.061814922371097897 6 -0.072740708896451095
		 7 -0.085736898231964467 8 -0.07580957848354529 9 -0.032904510903085389 10 -0.063251098819702742
		 11 -0.099964331948513563 12 -0.035298846281196998 13 -0.02823088850912395 14 -0.055313473125379341
		 15 0.025808874941918615 16 0.018257835266226947 17 0.058106829113551556 18 0.11911625967064816
		 19 0.12827056424918029 20 0.22991309040839097 21 0.22223572383900142 22 0.29520785080764461
		 23 0.30181138446025774 24 0.37108792570549592 25 0.38483475863656652 26 0.41814346436115013
		 27 0.42874869577258978 28 0.42427281364402547 29 0.42518932463788839 30 0.38701064644433153
		 31 0.37537440099514607 32 0.31327191961782941 33 0.28609994368441261 34 0.226968260894235
		 35 0.17795990828536878 36 0.15003011688571605 37 0.070053497797081421 38 0.10589703003739427
		 39 0.01776715871812793 40 0.0076268906818182649 41 0.0074072758952020501 42 -0.065932527022632359
		 43 -0.027220525660985623 44 -0.069534719169158932 45 -0.062109777494830112 46 -0.053961823660506364
		 47 -0.068202308395618819 48 -0.036984749130573126 49 -0.058216948452341766 50 -0.02757965961507541
		 51 -0.046610270429128978 52 -0.031697425192920639 53 -0.03898274534754595 54 -0.040654500284953203
		 55 -0.030425040267437659 56 -0.054474634579573848 57 -0.037287608598680744 58 -0.070955004628022442
		 59 -0.055677098522442549 60 -0.0728768622846101 61 -0.0710983291887122 62 -0.047875580185631664
		 63 -0.074775224986586189 64 0.0084482705652425306 65 -0.028458177599107102 66 0.016949008840181384
		 67 0.066149516757650378 68 0.035743044518039092 69 0.10400542357499497 70 0.16112307048517596
		 71 0.13744135550912417 72 0.17323968421662539 73 0.21337303794262197 74 0.26306064556633696
		 75 0.25078073421468206 76 0.24049348197513407 77 0.26208304199479437 78 0.27137106401936778
		 79 0.27835767403431094 80 0.2807279036281487;
createNode animCurveTL -n "vehicle_chassisGround_DRV_translateZ";
	rename -uid "996F036E-4755-5170-6DCA-61BF6A7D8D61";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -0.0012154869574500602 2 -0.0011514404986188403
		 3 -0.00095746640915408325 4 -0.0015014809702075522 5 -0.0018894937018003935 6 -0.0023160860801185491
		 7 -0.0028604513896881359 8 -0.0026524747747738745 9 -0.0012061343240379273 10 -0.0024086334158002799
		 11 -0.003972833919610428 12 -0.0014462488544449391 13 -0.0011845219324472076 14 -0.0023643891779917331
		 15 0.0011092785318388436 16 0.00078025069330958804 17 0.0024336736310184258 18 0.0048357999903889956
		 19 0.0049330974500659272 20 0.0082664091139437196 21 0.0072207616943001157 22 0.0084209598819531967
		 23 0.0072946105962531232 24 0.0070615423378808297 25 0.0052932866847005032 26 0.0033467119095786976
		 27 0.00094876401788592977 28 -0.0015516477017952317 29 -0.0040295677077144326 30 -0.0057919227298026269
		 31 -0.0076271898485252947 32 -0.007827542880986393 33 -0.008425477821832391 34 -0.0074995145673060169
		 35 -0.0064666140539974652 36 -0.0058140123117111087 37 -0.0028570129119216601 38 -0.0044595738864254084
		 39 -0.00075913693530570115 40 -0.0003277604987936466 41 -0.00031689148004691717 42 0.0027753547450774354
		 43 0.0011094574988113391 44 0.0027085335390616551 45 0.0022599990098525172 46 0.001805343244935715
		 47 0.0020254993009041376 48 0.0009484280756739186 49 0.0012148892559191078 50 0.00043754958261041615
		 51 0.00048514280416007131 52 0.00015166530209544829 53 -3.6445874698688583e-05 54 -0.00027100301570223245
		 55 -0.00037406504454960915 56 -0.00095691888188517466 57 -0.00084475557405179556
		 58 -0.0019208226292197358 59 -0.0017389924253348463 60 -0.0025196411458476391 61 -0.0026705502683426704
		 62 -0.0019026511048429293 63 -0.0031016416277018636 64 0.00035955223663085609 65 -0.0012227616848405143
		 66 0.00072738684349786206 67 0.0028140850694815542 68 0.001492301288108231 69 0.0042103130612428227
		 70 0.0063312406388670974 71 0.0051926803856060817 72 0.0062513140400767171 73 0.0073639854505677003
		 74 0.008732647913615374 75 0.0079648806641635806 76 0.007349676592352943 77 0.0077177873427082154
		 78 0.0077807458988791373 79 0.0078470268991973988 80 0.0078680147844036423;
createNode animCurveTA -n "vehicle_chassisGround_DRV_rotateX";
	rename -uid "EE38104A-45CE-6397-1934-17945585F2F8";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 1.6156498351992854 2 1.6256011765129625
		 3 1.6549353906213327 4 1.6936384626926728 5 1.750802559392814 6 1.8236878260467682
		 7 1.9108451285631727 8 2.0038697646915007 9 2.0992538463895012 10 2.1807790824860245
		 11 2.2758582765468138 12 2.3461599878079342 13 2.4026003537812182 14 2.447602415118737
		 15 2.4610533044442682 16 2.4470178960489988 17 2.3982666067472125 18 2.3247420347225698
		 19 2.2023906100301929 20 2.0591205926338323 21 1.8609384642677844 22 1.6339229273075802
		 23 1.384515360345977 24 1.0901503537543307 25 0.78802544793435081 26 0.4585647053468157
		 27 0.12678624780731493 28 -0.20953854460772053 29 -0.54297733180631835 30 -0.85740604869178849
		 31 -1.1640185877671756 32 -1.4313105573089355 33 -1.6868329788220264 34 -1.8924800204285819
		 35 -2.0810639326324996 36 -2.2192297998330655 37 -2.3354150080398557 38 -2.4114349432512712
		 39 -2.4465869932091837 40 -2.4607335229340577 41 -2.44968305858053 42 -2.4103769248655267
		 43 -2.3339746354279165 44 -2.2306684697599164 45 -2.0839070891019786 46 -1.9161626867266879
		 47 -1.701085091910695 48 -1.4689483870892726 49 -1.1954835387886018 50 -0.90890926130251581
		 51 -0.59633492378197372 52 -0.27414234341131821 53 0.053566396639833702 54 0.38192236566787974
		 55 0.70438413629350449 56 1.0063552505913465 57 1.2977978800284662 58 1.550647262442314
		 59 1.7889352954168654 60 1.9801176061340633 61 2.1510586553584821 62 2.2757888947041831
		 63 2.3752024973125034 64 2.4369587212251136 65 2.4602783140290296 66 2.4573764091343007
		 67 2.4359380501304657 68 2.3907312029536305 69 2.3181402005023948 70 2.2502278966576044
		 71 2.1636492600196657 72 2.0665935781473737 73 1.9766094506988736 74 1.9013001798614688
		 75 1.8191121220180331 76 1.7504523645798606 77 1.686743588417299 78 1.6423264046035633
		 79 1.6147591081452362 80 1.6054128420605738;
createNode animCurveTA -n "vehicle_chassisGround_DRV_rotateY";
	rename -uid "E453C226-4F9C-DAB1-DC0A-C984651A442F";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 0 2 0 3 0 4 0 5 0 6 0 7 0 8 0 9 0 10 0
		 11 0 12 0 13 0 14 0 15 0 16 0 17 0 18 0 19 0 20 0 21 0 22 0 23 0 24 0 25 0 26 0 27 0
		 28 0 29 0 30 0 31 0 32 0 33 0 34 0 35 0 36 0 37 0 38 0 39 0 40 0 41 0 42 0 43 0 44 0
		 45 0 46 0 47 0 48 0 49 0 50 0 51 0 52 0 53 0 54 0 55 0 56 0 57 0 58 0 59 0 60 0 61 0
		 62 0 63 0 64 0 65 0 66 0 67 0 68 0 69 0 70 0 71 0 72 0 73 0 74 0 75 0 76 0 77 0 78 0
		 79 0 80 0;
createNode animCurveTA -n "vehicle_chassisGround_DRV_rotateZ";
	rename -uid "A3B4F229-436D-5DDF-0BE3-60B693572305";
	setAttr ".tan" 18;
	setAttr ".wgt" no;
	setAttr -s 80 ".ktv[0:79]"  1 -0.17713575570802037 2 -0.17809735616882719
		 3 -0.18093376537352257 4 -0.18364426889000932 5 -0.18956213771128247 6 -0.19839541583058162
		 7 -0.20899913797652744 8 -0.21977940637983101 9 -0.23059704005729947 10 -0.23970018252450837
		 11 -0.25407778339069698 12 -0.26641977636513942 13 -0.27483194325561511 14 -0.28838831560364925
		 15 -0.2996802365813267 16 -0.30614926521878177 17 -0.31566174234025851 18 -0.31899375656671136
		 19 -0.32539008155092736 20 -0.32568332315724441 21 -0.32548198253863692 22 -0.3255445764402698
		 23 -0.32080775343949425 24 -0.31502202342471336 25 -0.30441157251396855 26 -0.29484341154140209
		 27 -0.27951412821956523 28 -0.26631761265282333 29 -0.24705688053642511 30 -0.23056220744997516
		 31 -0.20813927848534963 32 -0.19010912933428728 33 -0.1656416325928014 34 -0.14424814183504742
		 35 -0.11916891564379817 36 -0.0951683303256846 37 -0.071031623193857946 38 -0.044345114752126928
		 39 -0.023687206938794798 40 0.00038366662316458597 41 0.02255279664877833 42 0.0462311446853386
		 43 0.072641505378233703 44 0.096265120358598535 45 0.1225952127966292 46 0.14881116646167167
		 47 0.1732519620416548 48 0.20018163526697233 49 0.22185161758833882 50 0.24724740754784194
		 51 0.26591874813108252 52 0.28694331354031644 53 0.30192566037724333 54 0.31599030686211921
		 55 0.32878150525085381 56 0.33561569347838405 57 0.34393924064127585 58 0.34327470987523151
		 59 0.34639362100802251 60 0.34169355588938227 61 0.33965974104889618 62 0.33196757103214047
		 63 0.32525304176262698 64 0.31688630628066933 65 0.30347860325526066 66 0.29290058557286225
		 67 0.27932622732575418 68 0.26673613343103686 69 0.25418101525613718 70 0.24118598537063998
		 71 0.2276074926249585 72 0.21645740139532879 73 0.20605126008435473 74 0.19671666712794295
		 75 0.18673577137379194 76 0.17841523002891366 77 0.17225777760203576 78 0.16889483376077774
		 79 0.16622978204881406 80 0.16532633667790878;
select -ne :time1;
	setAttr ".o" 1;
	setAttr ".unw" 1;
select -ne :hardwareRenderingGlobals;
	setAttr ".otfna" -type "stringArray" 22 "NURBS Curves" "NURBS Surfaces" "Polygons" "Subdiv Surface" "Particles" "Particle Instance" "Fluids" "Strokes" "Image Planes" "UI" "Lights" "Cameras" "Locators" "Joints" "IK Handles" "Deformers" "Motion Trails" "Components" "Hair Systems" "Follicles" "Misc. UI" "Ornaments"  ;
	setAttr ".otfva" -type "Int32Array" 22 0 1 1 1 1 1
		 1 1 1 0 0 0 0 0 0 0 0 0
		 0 0 0 0 ;
	setAttr ".fprt" yes;
select -ne :renderPartition;
	setAttr -s 2 ".st";
select -ne :renderGlobalsList1;
select -ne :defaultShaderList1;
	setAttr -s 5 ".s";
select -ne :postProcessList1;
	setAttr -s 2 ".p";
select -ne :defaultRenderingList1;
select -ne :initialShadingGroup;
	setAttr -s 6 ".dsm";
	setAttr ".ro" yes;
select -ne :initialParticleSE;
	setAttr ".ro" yes;
select -ne :defaultRenderGlobals;
	addAttr -ci true -h true -sn "dss" -ln "defaultSurfaceShader" -dt "string";
	setAttr ".dss" -type "string" "lambert1";
select -ne :defaultResolution;
	setAttr ".pa" 1;
select -ne :defaultColorMgtGlobals;
	setAttr ".cfe" yes;
	setAttr ".cfp" -type "string" "<MAYA_RESOURCES>/OCIO-configs/Maya2022-default/config.ocio";
	setAttr ".vtn" -type "string" "ACES 1.0 SDR-video (sRGB)";
	setAttr ".vn" -type "string" "ACES 1.0 SDR-video";
	setAttr ".dn" -type "string" "sRGB";
	setAttr ".wsn" -type "string" "ACEScg";
	setAttr ".otn" -type "string" "ACES 1.0 SDR-video (sRGB)";
	setAttr ".potn" -type "string" "ACES 1.0 SDR-video (sRGB)";
select -ne :hardwareRenderGlobals;
	setAttr ".ctrs" 256;
	setAttr ".btrs" 512;
connectAttr "vehicle_root_parentConstraint.ctx" "vehicle_root_JNT.tx";
connectAttr "vehicle_root_parentConstraint.cty" "vehicle_root_JNT.ty";
connectAttr "vehicle_root_parentConstraint.ctz" "vehicle_root_JNT.tz";
connectAttr "vehicle_root_parentConstraint.crx" "vehicle_root_JNT.rx";
connectAttr "vehicle_root_parentConstraint.cry" "vehicle_root_JNT.ry";
connectAttr "vehicle_root_parentConstraint.crz" "vehicle_root_JNT.rz";
connectAttr "vehicle_root_JNT.s" "vehicle_chassis_JNT.is";
connectAttr "vehicle_chassis_parentConstraint.ctx" "vehicle_chassis_JNT.tx";
connectAttr "vehicle_chassis_parentConstraint.cty" "vehicle_chassis_JNT.ty";
connectAttr "vehicle_chassis_parentConstraint.ctz" "vehicle_chassis_JNT.tz";
connectAttr "vehicle_chassis_parentConstraint.crx" "vehicle_chassis_JNT.rx";
connectAttr "vehicle_chassis_parentConstraint.cry" "vehicle_chassis_JNT.ry";
connectAttr "vehicle_chassis_parentConstraint.crz" "vehicle_chassis_JNT.rz";
connectAttr "vehicle_chassis_JNT.s" "front_left_mount_JNT.is";
connectAttr "front_left_mount_JNT.s" "front_left_wheel_JNT.is";
connectAttr "front_left_wheel_parentConstraint.ctx" "front_left_wheel_JNT.tx";
connectAttr "front_left_wheel_parentConstraint.cty" "front_left_wheel_JNT.ty";
connectAttr "front_left_wheel_parentConstraint.ctz" "front_left_wheel_JNT.tz";
connectAttr "front_left_wheel_parentConstraint.crx" "front_left_wheel_JNT.rx";
connectAttr "front_left_wheel_parentConstraint.cry" "front_left_wheel_JNT.ry";
connectAttr "front_left_wheel_parentConstraint.crz" "front_left_wheel_JNT.rz";
connectAttr "front_left_wheel_JNT.s" "front_left_contact_JNT.is";
connectAttr "front_left_wheel_JNT.ro" "front_left_wheel_parentConstraint.cro";
connectAttr "front_left_wheel_JNT.pim" "front_left_wheel_parentConstraint.cpim";
connectAttr "front_left_wheel_JNT.rp" "front_left_wheel_parentConstraint.crp";
connectAttr "front_left_wheel_JNT.rpt" "front_left_wheel_parentConstraint.crt";
connectAttr "front_left_wheel_JNT.jo" "front_left_wheel_parentConstraint.cjo";
connectAttr "front_left_wheel_CTRL.t" "front_left_wheel_parentConstraint.tg[0].tt"
		;
connectAttr "front_left_wheel_CTRL.rp" "front_left_wheel_parentConstraint.tg[0].trp"
		;
connectAttr "front_left_wheel_CTRL.rpt" "front_left_wheel_parentConstraint.tg[0].trt"
		;
connectAttr "front_left_wheel_CTRL.r" "front_left_wheel_parentConstraint.tg[0].tr"
		;
connectAttr "front_left_wheel_CTRL.ro" "front_left_wheel_parentConstraint.tg[0].tro"
		;
connectAttr "front_left_wheel_CTRL.s" "front_left_wheel_parentConstraint.tg[0].ts"
		;
connectAttr "front_left_wheel_CTRL.pm" "front_left_wheel_parentConstraint.tg[0].tpm"
		;
connectAttr "front_left_wheel_parentConstraint.w0" "front_left_wheel_parentConstraint.tg[0].tw"
		;
connectAttr "vehicle_chassis_JNT.s" "front_right_mount_JNT.is";
connectAttr "front_right_mount_JNT.s" "front_right_wheel_JNT.is";
connectAttr "front_right_wheel_parentConstraint.ctx" "front_right_wheel_JNT.tx";
connectAttr "front_right_wheel_parentConstraint.cty" "front_right_wheel_JNT.ty";
connectAttr "front_right_wheel_parentConstraint.ctz" "front_right_wheel_JNT.tz";
connectAttr "front_right_wheel_parentConstraint.crx" "front_right_wheel_JNT.rx";
connectAttr "front_right_wheel_parentConstraint.cry" "front_right_wheel_JNT.ry";
connectAttr "front_right_wheel_parentConstraint.crz" "front_right_wheel_JNT.rz";
connectAttr "front_right_wheel_JNT.s" "front_right_contact_JNT.is";
connectAttr "front_right_wheel_JNT.ro" "front_right_wheel_parentConstraint.cro";
connectAttr "front_right_wheel_JNT.pim" "front_right_wheel_parentConstraint.cpim"
		;
connectAttr "front_right_wheel_JNT.rp" "front_right_wheel_parentConstraint.crp";
connectAttr "front_right_wheel_JNT.rpt" "front_right_wheel_parentConstraint.crt"
		;
connectAttr "front_right_wheel_JNT.jo" "front_right_wheel_parentConstraint.cjo";
connectAttr "front_right_wheel_CTRL.t" "front_right_wheel_parentConstraint.tg[0].tt"
		;
connectAttr "front_right_wheel_CTRL.rp" "front_right_wheel_parentConstraint.tg[0].trp"
		;
connectAttr "front_right_wheel_CTRL.rpt" "front_right_wheel_parentConstraint.tg[0].trt"
		;
connectAttr "front_right_wheel_CTRL.r" "front_right_wheel_parentConstraint.tg[0].tr"
		;
connectAttr "front_right_wheel_CTRL.ro" "front_right_wheel_parentConstraint.tg[0].tro"
		;
connectAttr "front_right_wheel_CTRL.s" "front_right_wheel_parentConstraint.tg[0].ts"
		;
connectAttr "front_right_wheel_CTRL.pm" "front_right_wheel_parentConstraint.tg[0].tpm"
		;
connectAttr "front_right_wheel_parentConstraint.w0" "front_right_wheel_parentConstraint.tg[0].tw"
		;
connectAttr "vehicle_chassis_JNT.s" "rear_left_mount_JNT.is";
connectAttr "rear_left_mount_JNT.s" "rear_left_wheel_JNT.is";
connectAttr "rear_left_wheel_parentConstraint.ctx" "rear_left_wheel_JNT.tx";
connectAttr "rear_left_wheel_parentConstraint.cty" "rear_left_wheel_JNT.ty";
connectAttr "rear_left_wheel_parentConstraint.ctz" "rear_left_wheel_JNT.tz";
connectAttr "rear_left_wheel_parentConstraint.crx" "rear_left_wheel_JNT.rx";
connectAttr "rear_left_wheel_parentConstraint.cry" "rear_left_wheel_JNT.ry";
connectAttr "rear_left_wheel_parentConstraint.crz" "rear_left_wheel_JNT.rz";
connectAttr "rear_left_wheel_JNT.s" "rear_left_contact_JNT.is";
connectAttr "rear_left_wheel_JNT.ro" "rear_left_wheel_parentConstraint.cro";
connectAttr "rear_left_wheel_JNT.pim" "rear_left_wheel_parentConstraint.cpim";
connectAttr "rear_left_wheel_JNT.rp" "rear_left_wheel_parentConstraint.crp";
connectAttr "rear_left_wheel_JNT.rpt" "rear_left_wheel_parentConstraint.crt";
connectAttr "rear_left_wheel_JNT.jo" "rear_left_wheel_parentConstraint.cjo";
connectAttr "rear_left_wheel_CTRL.t" "rear_left_wheel_parentConstraint.tg[0].tt"
		;
connectAttr "rear_left_wheel_CTRL.rp" "rear_left_wheel_parentConstraint.tg[0].trp"
		;
connectAttr "rear_left_wheel_CTRL.rpt" "rear_left_wheel_parentConstraint.tg[0].trt"
		;
connectAttr "rear_left_wheel_CTRL.r" "rear_left_wheel_parentConstraint.tg[0].tr"
		;
connectAttr "rear_left_wheel_CTRL.ro" "rear_left_wheel_parentConstraint.tg[0].tro"
		;
connectAttr "rear_left_wheel_CTRL.s" "rear_left_wheel_parentConstraint.tg[0].ts"
		;
connectAttr "rear_left_wheel_CTRL.pm" "rear_left_wheel_parentConstraint.tg[0].tpm"
		;
connectAttr "rear_left_wheel_parentConstraint.w0" "rear_left_wheel_parentConstraint.tg[0].tw"
		;
connectAttr "vehicle_chassis_JNT.s" "rear_right_mount_JNT.is";
connectAttr "rear_right_mount_JNT.s" "rear_right_wheel_JNT.is";
connectAttr "rear_right_wheel_parentConstraint.ctx" "rear_right_wheel_JNT.tx";
connectAttr "rear_right_wheel_parentConstraint.cty" "rear_right_wheel_JNT.ty";
connectAttr "rear_right_wheel_parentConstraint.ctz" "rear_right_wheel_JNT.tz";
connectAttr "rear_right_wheel_parentConstraint.crx" "rear_right_wheel_JNT.rx";
connectAttr "rear_right_wheel_parentConstraint.cry" "rear_right_wheel_JNT.ry";
connectAttr "rear_right_wheel_parentConstraint.crz" "rear_right_wheel_JNT.rz";
connectAttr "rear_right_wheel_JNT.s" "rear_right_contact_JNT.is";
connectAttr "rear_right_wheel_JNT.ro" "rear_right_wheel_parentConstraint.cro";
connectAttr "rear_right_wheel_JNT.pim" "rear_right_wheel_parentConstraint.cpim";
connectAttr "rear_right_wheel_JNT.rp" "rear_right_wheel_parentConstraint.crp";
connectAttr "rear_right_wheel_JNT.rpt" "rear_right_wheel_parentConstraint.crt";
connectAttr "rear_right_wheel_JNT.jo" "rear_right_wheel_parentConstraint.cjo";
connectAttr "rear_right_wheel_CTRL.t" "rear_right_wheel_parentConstraint.tg[0].tt"
		;
connectAttr "rear_right_wheel_CTRL.rp" "rear_right_wheel_parentConstraint.tg[0].trp"
		;
connectAttr "rear_right_wheel_CTRL.rpt" "rear_right_wheel_parentConstraint.tg[0].trt"
		;
connectAttr "rear_right_wheel_CTRL.r" "rear_right_wheel_parentConstraint.tg[0].tr"
		;
connectAttr "rear_right_wheel_CTRL.ro" "rear_right_wheel_parentConstraint.tg[0].tro"
		;
connectAttr "rear_right_wheel_CTRL.s" "rear_right_wheel_parentConstraint.tg[0].ts"
		;
connectAttr "rear_right_wheel_CTRL.pm" "rear_right_wheel_parentConstraint.tg[0].tpm"
		;
connectAttr "rear_right_wheel_parentConstraint.w0" "rear_right_wheel_parentConstraint.tg[0].tw"
		;
connectAttr "vehicle_chassis_JNT.ro" "vehicle_chassis_parentConstraint.cro";
connectAttr "vehicle_chassis_JNT.pim" "vehicle_chassis_parentConstraint.cpim";
connectAttr "vehicle_chassis_JNT.rp" "vehicle_chassis_parentConstraint.crp";
connectAttr "vehicle_chassis_JNT.rpt" "vehicle_chassis_parentConstraint.crt";
connectAttr "vehicle_chassis_JNT.jo" "vehicle_chassis_parentConstraint.cjo";
connectAttr "vehicle_chassis_CTRL.t" "vehicle_chassis_parentConstraint.tg[0].tt"
		;
connectAttr "vehicle_chassis_CTRL.rp" "vehicle_chassis_parentConstraint.tg[0].trp"
		;
connectAttr "vehicle_chassis_CTRL.rpt" "vehicle_chassis_parentConstraint.tg[0].trt"
		;
connectAttr "vehicle_chassis_CTRL.r" "vehicle_chassis_parentConstraint.tg[0].tr"
		;
connectAttr "vehicle_chassis_CTRL.ro" "vehicle_chassis_parentConstraint.tg[0].tro"
		;
connectAttr "vehicle_chassis_CTRL.s" "vehicle_chassis_parentConstraint.tg[0].ts"
		;
connectAttr "vehicle_chassis_CTRL.pm" "vehicle_chassis_parentConstraint.tg[0].tpm"
		;
connectAttr "vehicle_chassis_parentConstraint.w0" "vehicle_chassis_parentConstraint.tg[0].tw"
		;
connectAttr "vehicle_root_JNT.ro" "vehicle_root_parentConstraint.cro";
connectAttr "vehicle_root_JNT.pim" "vehicle_root_parentConstraint.cpim";
connectAttr "vehicle_root_JNT.rp" "vehicle_root_parentConstraint.crp";
connectAttr "vehicle_root_JNT.rpt" "vehicle_root_parentConstraint.crt";
connectAttr "vehicle_root_JNT.jo" "vehicle_root_parentConstraint.cjo";
connectAttr "vehicle_global_CTRL.t" "vehicle_root_parentConstraint.tg[0].tt";
connectAttr "vehicle_global_CTRL.rp" "vehicle_root_parentConstraint.tg[0].trp";
connectAttr "vehicle_global_CTRL.rpt" "vehicle_root_parentConstraint.tg[0].trt";
connectAttr "vehicle_global_CTRL.r" "vehicle_root_parentConstraint.tg[0].tr";
connectAttr "vehicle_global_CTRL.ro" "vehicle_root_parentConstraint.tg[0].tro";
connectAttr "vehicle_global_CTRL.s" "vehicle_root_parentConstraint.tg[0].ts";
connectAttr "vehicle_global_CTRL.pm" "vehicle_root_parentConstraint.tg[0].tpm";
connectAttr "vehicle_root_parentConstraint.w0" "vehicle_root_parentConstraint.tg[0].tw"
		;
connectAttr "vehicle_global_CTRL_translateX.o" "vehicle_global_CTRL.tx";
connectAttr "vehicle_global_CTRL_translateZ.o" "vehicle_global_CTRL.tz";
connectAttr "vehicle_global_CTRL_rotateY.o" "vehicle_global_CTRL.ry";
connectAttr "vehicle_chassisGround_DRV_translateX.o" "vehicle_chassisGround_DRV.tx"
		;
connectAttr "vehicle_chassisGround_DRV_translateY.o" "vehicle_chassisGround_DRV.ty"
		;
connectAttr "vehicle_chassisGround_DRV_translateZ.o" "vehicle_chassisGround_DRV.tz"
		;
connectAttr "vehicle_chassisGround_DRV_rotateX.o" "vehicle_chassisGround_DRV.rx"
		;
connectAttr "vehicle_chassisGround_DRV_rotateY.o" "vehicle_chassisGround_DRV.ry"
		;
connectAttr "vehicle_chassisGround_DRV_rotateZ.o" "vehicle_chassisGround_DRV.rz"
		;
connectAttr "vehicle_chassis_CTRL_steering.o" "vehicle_chassis_CTRL.steering";
connectAttr "front_left_suspension_DRV_translateX.o" "front_left_suspension_DRV.tx"
		;
connectAttr "front_left_suspension_DRV_translateY.o" "front_left_suspension_DRV.ty"
		;
connectAttr "front_left_suspension_DRV_translateZ.o" "front_left_suspension_DRV.tz"
		;
connectAttr "front_left_suspension_DRV_rotateX.o" "front_left_suspension_DRV.rx"
		;
connectAttr "front_left_suspension_DRV_rotateY.o" "front_left_suspension_DRV.ry"
		;
connectAttr "front_left_suspension_DRV_rotateZ.o" "front_left_suspension_DRV.rz"
		;
connectAttr "front_left_steer_DRV_translateX.o" "front_left_steer_DRV.tx";
connectAttr "front_left_steer_DRV_translateY.o" "front_left_steer_DRV.ty";
connectAttr "front_left_steer_DRV_translateZ.o" "front_left_steer_DRV.tz";
connectAttr "front_left_steer_DRV_rotateX.o" "front_left_steer_DRV.rx";
connectAttr "front_left_steer_DRV_rotateY.o" "front_left_steer_DRV.ry";
connectAttr "front_left_steer_DRV_rotateZ.o" "front_left_steer_DRV.rz";
connectAttr "front_left_spin_DRV_translateX.o" "front_left_spin_DRV.tx";
connectAttr "front_left_spin_DRV_translateY.o" "front_left_spin_DRV.ty";
connectAttr "front_left_spin_DRV_translateZ.o" "front_left_spin_DRV.tz";
connectAttr "front_left_spin_DRV_rotateX.o" "front_left_spin_DRV.rx";
connectAttr "front_left_spin_DRV_rotateY.o" "front_left_spin_DRV.ry";
connectAttr "front_left_spin_DRV_rotateZ.o" "front_left_spin_DRV.rz";
connectAttr "front_right_suspension_DRV_translateX.o" "front_right_suspension_DRV.tx"
		;
connectAttr "front_right_suspension_DRV_translateY.o" "front_right_suspension_DRV.ty"
		;
connectAttr "front_right_suspension_DRV_translateZ.o" "front_right_suspension_DRV.tz"
		;
connectAttr "front_right_suspension_DRV_rotateX.o" "front_right_suspension_DRV.rx"
		;
connectAttr "front_right_suspension_DRV_rotateY.o" "front_right_suspension_DRV.ry"
		;
connectAttr "front_right_suspension_DRV_rotateZ.o" "front_right_suspension_DRV.rz"
		;
connectAttr "front_right_steer_DRV_translateX.o" "front_right_steer_DRV.tx";
connectAttr "front_right_steer_DRV_translateY.o" "front_right_steer_DRV.ty";
connectAttr "front_right_steer_DRV_translateZ.o" "front_right_steer_DRV.tz";
connectAttr "front_right_steer_DRV_rotateX.o" "front_right_steer_DRV.rx";
connectAttr "front_right_steer_DRV_rotateY.o" "front_right_steer_DRV.ry";
connectAttr "front_right_steer_DRV_rotateZ.o" "front_right_steer_DRV.rz";
connectAttr "front_right_spin_DRV_translateX.o" "front_right_spin_DRV.tx";
connectAttr "front_right_spin_DRV_translateY.o" "front_right_spin_DRV.ty";
connectAttr "front_right_spin_DRV_translateZ.o" "front_right_spin_DRV.tz";
connectAttr "front_right_spin_DRV_rotateX.o" "front_right_spin_DRV.rx";
connectAttr "front_right_spin_DRV_rotateY.o" "front_right_spin_DRV.ry";
connectAttr "front_right_spin_DRV_rotateZ.o" "front_right_spin_DRV.rz";
connectAttr "rear_left_suspension_DRV_translateX.o" "rear_left_suspension_DRV.tx"
		;
connectAttr "rear_left_suspension_DRV_translateY.o" "rear_left_suspension_DRV.ty"
		;
connectAttr "rear_left_suspension_DRV_translateZ.o" "rear_left_suspension_DRV.tz"
		;
connectAttr "rear_left_suspension_DRV_rotateX.o" "rear_left_suspension_DRV.rx";
connectAttr "rear_left_suspension_DRV_rotateY.o" "rear_left_suspension_DRV.ry";
connectAttr "rear_left_suspension_DRV_rotateZ.o" "rear_left_suspension_DRV.rz";
connectAttr "rear_left_steer_DRV_translateX.o" "rear_left_steer_DRV.tx";
connectAttr "rear_left_steer_DRV_translateY.o" "rear_left_steer_DRV.ty";
connectAttr "rear_left_steer_DRV_translateZ.o" "rear_left_steer_DRV.tz";
connectAttr "rear_left_steer_DRV_rotateX.o" "rear_left_steer_DRV.rx";
connectAttr "rear_left_steer_DRV_rotateY.o" "rear_left_steer_DRV.ry";
connectAttr "rear_left_steer_DRV_rotateZ.o" "rear_left_steer_DRV.rz";
connectAttr "rear_left_spin_DRV_translateX.o" "rear_left_spin_DRV.tx";
connectAttr "rear_left_spin_DRV_translateY.o" "rear_left_spin_DRV.ty";
connectAttr "rear_left_spin_DRV_translateZ.o" "rear_left_spin_DRV.tz";
connectAttr "rear_left_spin_DRV_rotateX.o" "rear_left_spin_DRV.rx";
connectAttr "rear_left_spin_DRV_rotateY.o" "rear_left_spin_DRV.ry";
connectAttr "rear_left_spin_DRV_rotateZ.o" "rear_left_spin_DRV.rz";
connectAttr "rear_right_suspension_DRV_translateX.o" "rear_right_suspension_DRV.tx"
		;
connectAttr "rear_right_suspension_DRV_translateY.o" "rear_right_suspension_DRV.ty"
		;
connectAttr "rear_right_suspension_DRV_translateZ.o" "rear_right_suspension_DRV.tz"
		;
connectAttr "rear_right_suspension_DRV_rotateX.o" "rear_right_suspension_DRV.rx"
		;
connectAttr "rear_right_suspension_DRV_rotateY.o" "rear_right_suspension_DRV.ry"
		;
connectAttr "rear_right_suspension_DRV_rotateZ.o" "rear_right_suspension_DRV.rz"
		;
connectAttr "rear_right_steer_DRV_translateX.o" "rear_right_steer_DRV.tx";
connectAttr "rear_right_steer_DRV_translateY.o" "rear_right_steer_DRV.ty";
connectAttr "rear_right_steer_DRV_translateZ.o" "rear_right_steer_DRV.tz";
connectAttr "rear_right_steer_DRV_rotateX.o" "rear_right_steer_DRV.rx";
connectAttr "rear_right_steer_DRV_rotateY.o" "rear_right_steer_DRV.ry";
connectAttr "rear_right_steer_DRV_rotateZ.o" "rear_right_steer_DRV.rz";
connectAttr "rear_right_spin_DRV_translateX.o" "rear_right_spin_DRV.tx";
connectAttr "rear_right_spin_DRV_translateY.o" "rear_right_spin_DRV.ty";
connectAttr "rear_right_spin_DRV_translateZ.o" "rear_right_spin_DRV.tz";
connectAttr "rear_right_spin_DRV_rotateX.o" "rear_right_spin_DRV.rx";
connectAttr "rear_right_spin_DRV_rotateY.o" "rear_right_spin_DRV.ry";
connectAttr "rear_right_spin_DRV_rotateZ.o" "rear_right_spin_DRV.rz";
connectAttr "vehicle_RIG.debugGroundRays" "vehicle_ground_debug_GRP.v";
connectAttr "front_left_preview_GEO_parentConstraint1.ctx" "front_left_preview_GEO.tx"
		;
connectAttr "front_left_preview_GEO_parentConstraint1.cty" "front_left_preview_GEO.ty"
		;
connectAttr "front_left_preview_GEO_parentConstraint1.ctz" "front_left_preview_GEO.tz"
		;
connectAttr "front_left_preview_GEO_parentConstraint1.crx" "front_left_preview_GEO.rx"
		;
connectAttr "front_left_preview_GEO_parentConstraint1.cry" "front_left_preview_GEO.ry"
		;
connectAttr "front_left_preview_GEO_parentConstraint1.crz" "front_left_preview_GEO.rz"
		;
connectAttr "polyCylinder1.out" "front_left_preview_GEOShape.i";
connectAttr "front_left_preview_GEO.ro" "front_left_preview_GEO_parentConstraint1.cro"
		;
connectAttr "front_left_preview_GEO.pim" "front_left_preview_GEO_parentConstraint1.cpim"
		;
connectAttr "front_left_preview_GEO.rp" "front_left_preview_GEO_parentConstraint1.crp"
		;
connectAttr "front_left_preview_GEO.rpt" "front_left_preview_GEO_parentConstraint1.crt"
		;
connectAttr "front_left_wheel_JNT.t" "front_left_preview_GEO_parentConstraint1.tg[0].tt"
		;
connectAttr "front_left_wheel_JNT.rp" "front_left_preview_GEO_parentConstraint1.tg[0].trp"
		;
connectAttr "front_left_wheel_JNT.rpt" "front_left_preview_GEO_parentConstraint1.tg[0].trt"
		;
connectAttr "front_left_wheel_JNT.r" "front_left_preview_GEO_parentConstraint1.tg[0].tr"
		;
connectAttr "front_left_wheel_JNT.ro" "front_left_preview_GEO_parentConstraint1.tg[0].tro"
		;
connectAttr "front_left_wheel_JNT.s" "front_left_preview_GEO_parentConstraint1.tg[0].ts"
		;
connectAttr "front_left_wheel_JNT.pm" "front_left_preview_GEO_parentConstraint1.tg[0].tpm"
		;
connectAttr "front_left_wheel_JNT.jo" "front_left_preview_GEO_parentConstraint1.tg[0].tjo"
		;
connectAttr "front_left_wheel_JNT.ssc" "front_left_preview_GEO_parentConstraint1.tg[0].tsc"
		;
connectAttr "front_left_wheel_JNT.is" "front_left_preview_GEO_parentConstraint1.tg[0].tis"
		;
connectAttr "front_left_preview_GEO_parentConstraint1.w0" "front_left_preview_GEO_parentConstraint1.tg[0].tw"
		;
connectAttr "front_right_preview_GEO_parentConstraint1.ctx" "front_right_preview_GEO.tx"
		;
connectAttr "front_right_preview_GEO_parentConstraint1.cty" "front_right_preview_GEO.ty"
		;
connectAttr "front_right_preview_GEO_parentConstraint1.ctz" "front_right_preview_GEO.tz"
		;
connectAttr "front_right_preview_GEO_parentConstraint1.crx" "front_right_preview_GEO.rx"
		;
connectAttr "front_right_preview_GEO_parentConstraint1.cry" "front_right_preview_GEO.ry"
		;
connectAttr "front_right_preview_GEO_parentConstraint1.crz" "front_right_preview_GEO.rz"
		;
connectAttr "polyCylinder2.out" "front_right_preview_GEOShape.i";
connectAttr "front_right_preview_GEO.ro" "front_right_preview_GEO_parentConstraint1.cro"
		;
connectAttr "front_right_preview_GEO.pim" "front_right_preview_GEO_parentConstraint1.cpim"
		;
connectAttr "front_right_preview_GEO.rp" "front_right_preview_GEO_parentConstraint1.crp"
		;
connectAttr "front_right_preview_GEO.rpt" "front_right_preview_GEO_parentConstraint1.crt"
		;
connectAttr "front_right_wheel_JNT.t" "front_right_preview_GEO_parentConstraint1.tg[0].tt"
		;
connectAttr "front_right_wheel_JNT.rp" "front_right_preview_GEO_parentConstraint1.tg[0].trp"
		;
connectAttr "front_right_wheel_JNT.rpt" "front_right_preview_GEO_parentConstraint1.tg[0].trt"
		;
connectAttr "front_right_wheel_JNT.r" "front_right_preview_GEO_parentConstraint1.tg[0].tr"
		;
connectAttr "front_right_wheel_JNT.ro" "front_right_preview_GEO_parentConstraint1.tg[0].tro"
		;
connectAttr "front_right_wheel_JNT.s" "front_right_preview_GEO_parentConstraint1.tg[0].ts"
		;
connectAttr "front_right_wheel_JNT.pm" "front_right_preview_GEO_parentConstraint1.tg[0].tpm"
		;
connectAttr "front_right_wheel_JNT.jo" "front_right_preview_GEO_parentConstraint1.tg[0].tjo"
		;
connectAttr "front_right_wheel_JNT.ssc" "front_right_preview_GEO_parentConstraint1.tg[0].tsc"
		;
connectAttr "front_right_wheel_JNT.is" "front_right_preview_GEO_parentConstraint1.tg[0].tis"
		;
connectAttr "front_right_preview_GEO_parentConstraint1.w0" "front_right_preview_GEO_parentConstraint1.tg[0].tw"
		;
connectAttr "rear_left_preview_GEO_parentConstraint1.ctx" "rear_left_preview_GEO.tx"
		;
connectAttr "rear_left_preview_GEO_parentConstraint1.cty" "rear_left_preview_GEO.ty"
		;
connectAttr "rear_left_preview_GEO_parentConstraint1.ctz" "rear_left_preview_GEO.tz"
		;
connectAttr "rear_left_preview_GEO_parentConstraint1.crx" "rear_left_preview_GEO.rx"
		;
connectAttr "rear_left_preview_GEO_parentConstraint1.cry" "rear_left_preview_GEO.ry"
		;
connectAttr "rear_left_preview_GEO_parentConstraint1.crz" "rear_left_preview_GEO.rz"
		;
connectAttr "polyCylinder3.out" "rear_left_preview_GEOShape.i";
connectAttr "rear_left_preview_GEO.ro" "rear_left_preview_GEO_parentConstraint1.cro"
		;
connectAttr "rear_left_preview_GEO.pim" "rear_left_preview_GEO_parentConstraint1.cpim"
		;
connectAttr "rear_left_preview_GEO.rp" "rear_left_preview_GEO_parentConstraint1.crp"
		;
connectAttr "rear_left_preview_GEO.rpt" "rear_left_preview_GEO_parentConstraint1.crt"
		;
connectAttr "rear_left_wheel_JNT.t" "rear_left_preview_GEO_parentConstraint1.tg[0].tt"
		;
connectAttr "rear_left_wheel_JNT.rp" "rear_left_preview_GEO_parentConstraint1.tg[0].trp"
		;
connectAttr "rear_left_wheel_JNT.rpt" "rear_left_preview_GEO_parentConstraint1.tg[0].trt"
		;
connectAttr "rear_left_wheel_JNT.r" "rear_left_preview_GEO_parentConstraint1.tg[0].tr"
		;
connectAttr "rear_left_wheel_JNT.ro" "rear_left_preview_GEO_parentConstraint1.tg[0].tro"
		;
connectAttr "rear_left_wheel_JNT.s" "rear_left_preview_GEO_parentConstraint1.tg[0].ts"
		;
connectAttr "rear_left_wheel_JNT.pm" "rear_left_preview_GEO_parentConstraint1.tg[0].tpm"
		;
connectAttr "rear_left_wheel_JNT.jo" "rear_left_preview_GEO_parentConstraint1.tg[0].tjo"
		;
connectAttr "rear_left_wheel_JNT.ssc" "rear_left_preview_GEO_parentConstraint1.tg[0].tsc"
		;
connectAttr "rear_left_wheel_JNT.is" "rear_left_preview_GEO_parentConstraint1.tg[0].tis"
		;
connectAttr "rear_left_preview_GEO_parentConstraint1.w0" "rear_left_preview_GEO_parentConstraint1.tg[0].tw"
		;
connectAttr "rear_right_preview_GEO_parentConstraint1.ctx" "rear_right_preview_GEO.tx"
		;
connectAttr "rear_right_preview_GEO_parentConstraint1.cty" "rear_right_preview_GEO.ty"
		;
connectAttr "rear_right_preview_GEO_parentConstraint1.ctz" "rear_right_preview_GEO.tz"
		;
connectAttr "rear_right_preview_GEO_parentConstraint1.crx" "rear_right_preview_GEO.rx"
		;
connectAttr "rear_right_preview_GEO_parentConstraint1.cry" "rear_right_preview_GEO.ry"
		;
connectAttr "rear_right_preview_GEO_parentConstraint1.crz" "rear_right_preview_GEO.rz"
		;
connectAttr "polyCylinder4.out" "rear_right_preview_GEOShape.i";
connectAttr "rear_right_preview_GEO.ro" "rear_right_preview_GEO_parentConstraint1.cro"
		;
connectAttr "rear_right_preview_GEO.pim" "rear_right_preview_GEO_parentConstraint1.cpim"
		;
connectAttr "rear_right_preview_GEO.rp" "rear_right_preview_GEO_parentConstraint1.crp"
		;
connectAttr "rear_right_preview_GEO.rpt" "rear_right_preview_GEO_parentConstraint1.crt"
		;
connectAttr "rear_right_wheel_JNT.t" "rear_right_preview_GEO_parentConstraint1.tg[0].tt"
		;
connectAttr "rear_right_wheel_JNT.rp" "rear_right_preview_GEO_parentConstraint1.tg[0].trp"
		;
connectAttr "rear_right_wheel_JNT.rpt" "rear_right_preview_GEO_parentConstraint1.tg[0].trt"
		;
connectAttr "rear_right_wheel_JNT.r" "rear_right_preview_GEO_parentConstraint1.tg[0].tr"
		;
connectAttr "rear_right_wheel_JNT.ro" "rear_right_preview_GEO_parentConstraint1.tg[0].tro"
		;
connectAttr "rear_right_wheel_JNT.s" "rear_right_preview_GEO_parentConstraint1.tg[0].ts"
		;
connectAttr "rear_right_wheel_JNT.pm" "rear_right_preview_GEO_parentConstraint1.tg[0].tpm"
		;
connectAttr "rear_right_wheel_JNT.jo" "rear_right_preview_GEO_parentConstraint1.tg[0].tjo"
		;
connectAttr "rear_right_wheel_JNT.ssc" "rear_right_preview_GEO_parentConstraint1.tg[0].tsc"
		;
connectAttr "rear_right_wheel_JNT.is" "rear_right_preview_GEO_parentConstraint1.tg[0].tis"
		;
connectAttr "rear_right_preview_GEO_parentConstraint1.w0" "rear_right_preview_GEO_parentConstraint1.tg[0].tw"
		;
connectAttr "vehicle_chassis_preview_GEO_parentConstraint1.ctx" "vehicle_chassis_preview_GEO.tx"
		;
connectAttr "vehicle_chassis_preview_GEO_parentConstraint1.cty" "vehicle_chassis_preview_GEO.ty"
		;
connectAttr "vehicle_chassis_preview_GEO_parentConstraint1.ctz" "vehicle_chassis_preview_GEO.tz"
		;
connectAttr "vehicle_chassis_preview_GEO_parentConstraint1.crx" "vehicle_chassis_preview_GEO.rx"
		;
connectAttr "vehicle_chassis_preview_GEO_parentConstraint1.cry" "vehicle_chassis_preview_GEO.ry"
		;
connectAttr "vehicle_chassis_preview_GEO_parentConstraint1.crz" "vehicle_chassis_preview_GEO.rz"
		;
connectAttr "polyCube1.out" "vehicle_chassis_preview_GEOShape.i";
connectAttr "vehicle_chassis_preview_GEO.ro" "vehicle_chassis_preview_GEO_parentConstraint1.cro"
		;
connectAttr "vehicle_chassis_preview_GEO.pim" "vehicle_chassis_preview_GEO_parentConstraint1.cpim"
		;
connectAttr "vehicle_chassis_preview_GEO.rp" "vehicle_chassis_preview_GEO_parentConstraint1.crp"
		;
connectAttr "vehicle_chassis_preview_GEO.rpt" "vehicle_chassis_preview_GEO_parentConstraint1.crt"
		;
connectAttr "vehicle_chassis_JNT.t" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].tt"
		;
connectAttr "vehicle_chassis_JNT.rp" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].trp"
		;
connectAttr "vehicle_chassis_JNT.rpt" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].trt"
		;
connectAttr "vehicle_chassis_JNT.r" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].tr"
		;
connectAttr "vehicle_chassis_JNT.ro" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].tro"
		;
connectAttr "vehicle_chassis_JNT.s" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].ts"
		;
connectAttr "vehicle_chassis_JNT.pm" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].tpm"
		;
connectAttr "vehicle_chassis_JNT.jo" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].tjo"
		;
connectAttr "vehicle_chassis_JNT.ssc" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].tsc"
		;
connectAttr "vehicle_chassis_JNT.is" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].tis"
		;
connectAttr "vehicle_chassis_preview_GEO_parentConstraint1.w0" "vehicle_chassis_preview_GEO_parentConstraint1.tg[0].tw"
		;
connectAttr "polyPlane1.out" "vehicle_demo_ground_GEOShape.i";
relationship "link" ":lightLinker1" ":initialShadingGroup.message" ":defaultLightSet.message";
relationship "link" ":lightLinker1" ":initialParticleSE.message" ":defaultLightSet.message";
relationship "shadowLink" ":lightLinker1" ":initialShadingGroup.message" ":defaultLightSet.message";
relationship "shadowLink" ":lightLinker1" ":initialParticleSE.message" ":defaultLightSet.message";
connectAttr "layerManager.dli[0]" "defaultLayer.id";
connectAttr "renderLayerManager.rlmi[0]" "defaultRenderLayer.rlid";
connectAttr "defaultRenderLayer.msg" ":defaultRenderingList1.r" -na;
connectAttr "front_left_preview_GEOShape.iog" ":initialShadingGroup.dsm" -na;
connectAttr "front_right_preview_GEOShape.iog" ":initialShadingGroup.dsm" -na;
connectAttr "rear_left_preview_GEOShape.iog" ":initialShadingGroup.dsm" -na;
connectAttr "rear_right_preview_GEOShape.iog" ":initialShadingGroup.dsm" -na;
connectAttr "vehicle_chassis_preview_GEOShape.iog" ":initialShadingGroup.dsm" -na
		;
connectAttr "vehicle_demo_ground_GEOShape.iog" ":initialShadingGroup.dsm" -na;
// End of vehicle_rig_demo.ma

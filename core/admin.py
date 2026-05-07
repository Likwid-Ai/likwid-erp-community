from django.contrib import admin
from core.models import Usersignup, AccDetails, Profile_Details, Service, Articles, Product, Primary_Industry, Secondary, Sector, User_Industry

class Signup_Admin(admin.ModelAdmin):
    list_display=('username', 'first_name', 'last_name', 'email', 'password', 'user_passauth')

#class Signin_Admin(admin.ModelAdmin):
    #list_display=('user_name', 'user_email', 'user_pass')


class AccDetails_Admin(admin.ModelAdmin):
    list_display=('com_name', 'com_type', 'com_foundyear', 'com_revenue', 'com_phone', 'com_website', 'com_des_long', 'com_des_short', 'com_gstin', 'com_pan', 'com_tan')

class Profile_Details_Admin(admin.ModelAdmin):
    list_display=('user', 'profile_picture', 'profile_text', 'cover_picture', 'cover_text', 'post_picture')

class Service_Admin(admin.ModelAdmin):
    list_display = ('user', 'serv_name', 'serv_keyword', 'serv_description', 'serv_target_clients', 'serv_image')

class Product_Admin(admin.ModelAdmin):
    list_display = ('user', 'prod_name', 'prod_description', 'prod_MOQ', 'prod_price', 'prod_image', 'created', 'product_slug')

class Articles_Admin(admin.ModelAdmin):
    list_display = ('user', 'title', 'introduction', 'body', 'closure', 'article_image')

class Primary_Admin(admin.ModelAdmin):
    list_display = ('prim_ind', 'prim_description', 'industry_size', 'number', 'growth')

class Secondary_Admin(admin.ModelAdmin):
    list_display = ('prim_ind', 'sec_industry', 'sec_des', 'slug')


class User_InfoAdmin(admin.ModelAdmin):
    list_display = ( 'user','com_prim_ind', 'com_seb_ind', 'com_sector')


#class Setting_Admin(admin.ModelAdmin):
    #list_display=('client_firstname', 'client_companyname', 'client_lastname', 'client_foundyear', 'client_GSTIN', 'client_contact_1_prefix', 'client_contact_1', 'client_contact_2_prefix', 'client_contact_2', 'client_business_description_long', 'client_business_description_short', 'new_pass', 'new_pass_auth')

#class Setting_Industry_Admin(admin.ModelAdmin):
    #list_display=('industry', 'sub_industry', 'sector')



    
admin.site.register(Usersignup,Signup_Admin)
admin.site.register(AccDetails, AccDetails_Admin)
admin.site.register(Profile_Details, Profile_Details_Admin )
admin.site.register(Service, Service_Admin)
admin.site.register(Product,Product_Admin)
admin.site.register(Articles,Articles_Admin)
admin.site.register(Primary_Industry,Primary_Admin)
admin.site.register(Secondary,Secondary_Admin)
admin.site.register(User_Industry,User_InfoAdmin)


#admin.site.register(Setting,Setting_Admin)
#admin.site.register(Setting_Industry,Setting_Industry_Admin)









    

# Register your models here.
